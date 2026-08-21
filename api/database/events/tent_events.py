import os
from datetime import datetime, timezone

import sentry_sdk
from pydantic import BaseModel
from sqlalchemy import desc, func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.data_mining.path_guard import db_path_error
from backend.services.tenant_manager import MultiTenantDBManager
from backend.utils.encryption import decrypt_config, encrypt_config
from backend.utils.logger import logging

from ...config import get_tent_root
from ...constants import ActionType, DatabaseType, TableName, TentStatus, UserRole
from ...plans import get_plan_limits
from ...tasks.tent_conversion import sanitize_identifier
from ...utils import to_dict
from ...utils.data_upload import UPLOAD_DB_TYPES
from ...utils.modify_helpers import get_current_snapshot
from ..models import TentDatabase
from .modify_events import ModificationCRUD

logger = logging.getLogger("sfa.tent_events")


class TentCRUD:
    @staticmethod
    async def create(
        db: Session, tent_data: dict | BaseModel, actor_id
    ) -> TentDatabase:
        from .company_events import CompanyCRUD  # Lazy Import
        from .user_events import UserCRUD  # Lazy Import

        data = to_dict(tent_data)
        raw_config = dict(data.get("connection_config") or {})
        data = TentCRUD._get_encrypt_config(data, company_id=data.get("company_id"))
        company_id = data.get("company_id")

        company = None
        company_old_snapshot = None
        limits = None
        if company_id:
            company = CompanyCRUD.get_by_id(db, company_id)
            actor = UserCRUD.get_by_id(db, actor_id)
            is_company_member = bool(actor and actor.company_id == company_id)
            is_admin_role = bool(
                actor and actor.role in (UserRole.SUPERADMIN, UserRole.ADMIN)
            )
            if company and is_company_member and is_admin_role:
                limits = get_plan_limits(company.plan)

                if company.databases_count >= limits["dbs"]:
                    raise ValueError(
                        f"Plan limit reached. You can only have {limits['dbs']} databases."
                    )

                existing = TentCRUD.get_by_name_and_company(db, data.get("db_name", ""), company_id)
                if existing:
                    raise ValueError(
                        f"A database with the name '{data.get('db_name')}' already exists."
                    )

                company_old_snapshot = get_current_snapshot(company)

            else:
                logger.warning(
                    "Unauthorized access attempt in TentCRUD (actor=%s, company=%s)",
                    actor_id, company_id,
                )
                raise PermissionError("Unauthorized: user is not an admin of this company.")

        # CSV/Excel uploads are converted into a durable SQLite database named
        # after the source file. The tent row is created immediately with
        # db_status "converting" and the actual import runs in the background
        # (see convert_csv_in_background / convert_excel_in_background) so the
        # HTTP request returns instantly.
        is_csv = data.get("db_type") == DatabaseType.CSV.value
        is_excel = data.get("db_type") == DatabaseType.EXCEL.value

        new_tent = TentDatabase(**data)
        db.add(new_tent)
        db.flush()

        incoming_table_count = 0
        incoming_size_mb = 0.0
        if is_csv:
            csv_path = (raw_config.get("PATH") or raw_config.get("path") or "").strip()
            if not csv_path or not os.path.isfile(csv_path):
                raise ValueError("Uploaded CSV file was not found.")

            csv_real = os.path.realpath(csv_path)
            company_dir = os.path.dirname(csv_real)
            csv_base = sanitize_identifier(os.path.splitext(os.path.basename(csv_real))[0])
            db_path = os.path.join(company_dir, f"{csv_base or 'csv_table'}.db")
            counter = 1
            while os.path.exists(db_path):
                db_path = os.path.join(company_dir, f"{csv_base}_{counter}.db")
                counter += 1

            new_tent.db_type = DatabaseType.SQLITE.value
            new_tent.connection_config = encrypt_config(
                {
                    "PATH": csv_path,
                    "TARGET_PATH": db_path,
                    "ACTOR_ID": actor_id,
                    "TIMEOUT": 30,
                }
            )
            new_tent.cached_schema = None
            new_tent.is_connected = False
            new_tent.is_active = False
            new_tent.db_status = TentStatus.CONVERTING
            new_tent.last_synced = None
        elif is_excel:
            excel_path = (raw_config.get("PATH") or raw_config.get("path") or "").strip()
            if not excel_path or not os.path.isfile(excel_path):
                raise ValueError("Uploaded Excel file was not found.")

            excel_real = os.path.realpath(excel_path)
            company_dir = os.path.dirname(excel_real)
            excel_base = sanitize_identifier(os.path.splitext(os.path.basename(excel_real))[0])
            db_path = os.path.join(company_dir, f"{excel_base or 'excel_table'}.db")
            counter = 1
            while os.path.exists(db_path):
                db_path = os.path.join(company_dir, f"{excel_base}_{counter}.db")
                counter += 1

            new_tent.db_type = DatabaseType.SQLITE.value
            new_tent.connection_config = encrypt_config(
                {
                    "PATH": excel_path,
                    "TARGET_PATH": db_path,
                    "ACTOR_ID": actor_id,
                    "TIMEOUT": 30,
                }
            )
            new_tent.cached_schema = None
            new_tent.is_connected = False
            new_tent.is_active = False
            new_tent.db_status = TentStatus.CONVERTING
            new_tent.last_synced = None
        else:
            schema_response = await MultiTenantDBManager.get_schema_for_tent(new_tent)

            if not schema_response.get("success"):
                raise ValueError(f"Failed to connect and verify database: {schema_response.get('message')}")

            res_data = schema_response.get("data", {})
            incoming_table_count = res_data.get("total_tables", 0)

            if (company.total_tables_count + incoming_table_count) > limits["tables"]:
                raise ValueError(
                    f"Table limit reached. This would bring your total to "
                    f"{company.total_tables_count + incoming_table_count}/{limits['tables']} tables."
                )

            if new_tent.db_type in UPLOAD_DB_TYPES:
                incoming_size_mb = res_data.get("total_size_mb", 0.0)
                if (company.total_storage_mb + incoming_size_mb) > limits["storage_mb"]:
                    raise ValueError(
                        f"Storage limit reached. This database ({incoming_size_mb}MB) would exceed "
                        f"your remaining quota of {round(limits['storage_mb'] - company.total_storage_mb, 2)}MB."
                    )

            new_tent.cached_schema = res_data
            new_tent.is_connected = True
            # A database with no tables is added but stays inactive — it cannot
            # be used (activation is blocked) until it has data.
            new_tent.is_active = incoming_table_count > 0
            new_tent.last_synced = datetime.now(timezone.utc)

        if company:
            company.databases_count += 1
            company.total_tables_count += incoming_table_count

            if new_tent.db_type in UPLOAD_DB_TYPES:
                company.total_storage_mb += incoming_size_mb

            ModificationCRUD.record_modification(
                db,
                TableName.COMPANIES,
                company.company_id,
                ActionType.UPDATE,
                actor_id,
                company_old_snapshot,
            )

        ModificationCRUD.record_modification(
            db, TableName.TENTS, new_tent.db_id, ActionType.CREATE, actor_id, None
        )

        try:
            db.commit()
        except SQLAlchemyError as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("TentCRUD.create commit failed: %s", e)
            raise
        db.refresh(new_tent)

        return new_tent

    @staticmethod
    def get_by_id(db: Session, db_id: int) -> TentDatabase | None:
        return db.query(TentDatabase).filter(TentDatabase.db_id == db_id).first()

    @staticmethod
    def table_count(tent: TentDatabase | None) -> int:
        """Number of tables in a tent's cached schema (0 if unknown/empty)."""
        if tent is None:
            return 0
        raw = tent.cached_schema or {}
        data = raw.get("data") if isinstance(raw, dict) and "data" in raw else raw
        if not isinstance(data, dict):
            return 0
        try:
            return max(0, int(data.get("total_tables") or 0))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def get_tents_by_company(
        db: Session,
        company_id: int,
    ) -> list[TentDatabase]:
        return (
            db.query(TentDatabase)
            .filter(TentDatabase.company_id == company_id)
            .order_by(desc(TentDatabase.db_created_at))
            .all()
        )

    @staticmethod
    def get_by_name_and_company(db: Session, db_name: str, company_id: int):
        return (
            db.query(TentDatabase)
            .filter(TentDatabase.db_name == db_name, TentDatabase.company_id == company_id)
            .first()
        )

    @staticmethod
    def get_all_active_count(db: Session) -> int:
        return (
            db.query(func.count(TentDatabase.db_id))
            .filter(TentDatabase.is_active.is_(True))
            .scalar()
        )

    @staticmethod
    def update(
        db: Session, db_id: int, updated_data: dict | BaseModel, actor_id
    ) -> TentDatabase | None:
        tent_record = TentCRUD.get_by_id(db, db_id)
        if tent_record:
            snapshot_before_update = get_current_snapshot(tent_record)
            data = to_dict(updated_data, for_update=True)

            data = TentCRUD._get_encrypt_config(data, company_id=tent_record.company_id)

            for key, value in data.items():
                if hasattr(tent_record, key):
                    setattr(tent_record, key, value)

            ModificationCRUD.record_modification(
                db,
                TableName.TENTS,
                db_id,
                ActionType.UPDATE,
                actor_id,
                snapshot_before_update,
            )
            try:
                db.commit()
            except SQLAlchemyError as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("TentCRUD.update commit failed (db_id=%s): %s", db_id, e)
                raise
            db.refresh(tent_record)
        return tent_record

    @staticmethod
    async def delete(db: Session, db_id: int, actor_id: int) -> bool:
        from .company_events import CompanyCRUD  # Lazy Import

        tent_record = TentCRUD.get_by_id(db, db_id)
        if not tent_record:
            return False

        try:
            if tent_record.company_id:
                company = CompanyCRUD.get_by_id(db, tent_record.company_id)
                if company:
                    company_old_snapshot = get_current_snapshot(company)

                    company.databases_count = max(0, company.databases_count - 1)
                    old_schema_data = tent_record.cached_schema or {}
                    tables_to_remove = old_schema_data.get("total_tables", 0)
                    company.total_tables_count = max(0, company.total_tables_count - tables_to_remove)

                    if tent_record.db_type in UPLOAD_DB_TYPES:
                        size_to_remove = old_schema_data.get("total_size_mb", 0.0)
                        company.total_storage_mb = max(0.0, company.total_storage_mb - size_to_remove)

                    settings = company.settings if isinstance(company.settings, dict) else {}
                    changed = False
                    for key in ("graph_config_1", "graph_config_2"):
                        cfg = settings.get(key)
                        if isinstance(cfg, dict) and cfg.get("tent_id") == db_id:
                            settings[key] = {}
                            changed = True
                    if changed:
                        company.settings = settings

                    ModificationCRUD.record_modification(
                        db,
                        TableName.COMPANIES,
                        company.company_id,
                        ActionType.UPDATE,
                        actor_id,
                        company_old_snapshot,
                    )

            ModificationCRUD.record_modification(
                db,
                TableName.TENTS,
                db_id,
                ActionType.DELETE,
                actor_id,
                get_current_snapshot(tent_record),
            )

            await MultiTenantDBManager.disconnect_tent(db_id)

            TentCRUD._delete_uploaded_file(tent_record)

            db.delete(tent_record)
            try:
                db.commit()
            except SQLAlchemyError as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("TentCRUD.delete commit failed (db_id=%s): %s", db_id, e)
                raise
            return True
        except SQLAlchemyError as e:
            try:
                db.rollback()
            except SQLAlchemyError:
                pass
            sentry_sdk.capture_exception(e)
            logger.error("TentCRUD.delete failed (db_id=%s): %s", db_id, e)
            raise

    @staticmethod
    def _delete_uploaded_file(tent_record: TentDatabase) -> None:
        """Best-effort removal of the uploaded SQLite/CSV/Excel file on tent delete.

        Only files inside TENT_FILE_ROOT are ever touched; legacy paths that
        predate the upload feature are left alone.
        """
        if tent_record.db_type not in UPLOAD_DB_TYPES:
            return
        try:
            config = decrypt_config(tent_record.connection_config)
        except (TypeError, ValueError) as e:
            sentry_sdk.capture_exception(e)
            return
        path = config.get("PATH") or config.get("path")
        target_path = config.get("TARGET_PATH") or config.get("target_path")
        if not path:
            return
        try:
            root = get_tent_root()
            real = os.path.realpath(path)
        except (TypeError, ValueError) as e:
            sentry_sdk.capture_exception(e)
            return
        if real.startswith(root + os.sep) and os.path.isfile(real):
            try:
                os.remove(real)
            except OSError as e:
                logger.warning(
                    "tent_events.delete_file_failed | path=%s error=%s", real, e
                )
        # Also remove the converted .db if the source was CSV/Excel
        if target_path:
            try:
                real_db = os.path.realpath(target_path)
                if real_db.startswith(root + os.sep) and os.path.isfile(real_db):
                    os.remove(real_db)
            except OSError:
                pass

    @staticmethod
    def _get_encrypt_config(data: dict, company_id: int | None = None):
        if data.get("connection_config"):
            db_type = data.get("db_type")
            path = data["connection_config"].get("PATH") or data["connection_config"].get("path")
            if path:
                path_error = db_path_error(path, db_type, company_id=company_id)
                if path_error:
                    raise ValueError(f"Invalid database PATH: {path_error}")
            data["connection_config"] = encrypt_config(data["connection_config"])
        return data

    # ── Read helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def get_by_id_and_company(db: Session, tent_id: int, company_id: int) -> TentDatabase | None:
        return db.query(TentDatabase).filter(
            TentDatabase.db_id == tent_id,
            TentDatabase.company_id == company_id,
        ).first()

    @staticmethod
    def get_active_by_company_and_ids(db: Session, company_id: int, tent_ids: list[int]) -> list[TentDatabase]:
        if not tent_ids:
            return []
        return db.query(TentDatabase).filter(
            TentDatabase.company_id == company_id,
            TentDatabase.db_id.in_(tent_ids),
            TentDatabase.is_active.is_(True),
        ).all()

    # ── Mutation helpers ──────────────────────────────────────────────────────

    @staticmethod
    def set_connect_by_id(
        db: Session, tent: TentDatabase, *, is_connected: bool, is_active: bool | None = None
    ) -> None:
        tent.is_connected = is_connected
        if is_active is not None:
            tent.is_active = is_active
        try:
            db.commit()
        except SQLAlchemyError as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("TentCRUD.set_connect_by_id commit failed: %s", e)
            raise

    @staticmethod
    def set_schema_by_id(
        db: Session,
        tent: TentDatabase,
        new_schema: dict,
        *,
        empty: bool | None = None,
    ) -> None:
        tent.cached_schema = new_schema
        tent.is_connected = True
        tent.last_synced = datetime.now(timezone.utc)
        if empty is None:
            empty = TentCRUD.table_count(tent) == 0
        if empty:
            tent.is_active = False
        try:
            db.commit()
        except SQLAlchemyError as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("TentCRUD.set_schema_by_id commit failed: %s", e)
            raise

    @staticmethod
    def apply_upload_result(
        db: Session,
        tent: TentDatabase,
        company,
        *,
        connection_config: dict,
        new_schema: dict | None,
        was_pending: bool,
        actor_id: int,
    ) -> None:
        old_schema = tent.cached_schema or {}
        old_tables = int(old_schema.get("total_tables", 0))
        old_size_mb = float(old_schema.get("total_size_mb", 0.0))

        tent.connection_config = TentCRUD._get_encrypt_config(
            {"connection_config": connection_config},
            company_id=company.company_id,
        )["connection_config"]

        if new_schema:
            new_tables = int(new_schema.get("total_tables", 0))
            new_size_mb = float(new_schema.get("total_size_mb", 0.0))
            tent.cached_schema = new_schema
            tent.is_connected = True
            tent.db_status = TentStatus.READY
            if was_pending and new_tables > 0:
                tent.is_active = True
            tent.last_synced = datetime.now(timezone.utc)
        else:
            new_tables = 0
            new_size_mb = 0.0
            tent.is_connected = False

        company.total_tables_count = max(0, int(company.total_tables_count or 0) - old_tables + new_tables)
        company.total_storage_mb = max(0.0, round(float(company.total_storage_mb or 0.0) - old_size_mb + new_size_mb, 2))

        ModificationCRUD.record_modification(
            db, TableName.TENTS, tent.db_id, ActionType.UPDATE, actor_id,
            get_current_snapshot(tent),
        )
        ModificationCRUD.record_modification(
            db, TableName.COMPANIES, company.company_id, ActionType.UPDATE, actor_id,
            get_current_snapshot(company),
        )
        try:
            db.commit()
        except SQLAlchemyError as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("TentCRUD.apply_upload_result commit failed: %s", e)
            raise
