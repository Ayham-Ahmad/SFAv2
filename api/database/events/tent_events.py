from sqlalchemy.orm import Session
from sqlalchemy import desc
from typing import Union, Optional, List, Dict
from pydantic import BaseModel
from datetime import datetime, timezone
import os
import sentry_sdk

from ..models import TentDatabase, Company
from .modify_events import record_modification, get_current_snapshot
from ...constants import TableName, ActionType, DatabaseType, UserRole
from ...plans import PLAN_LIMITS
from ...utils import to_dict
from ...config import settings
from ...tasks.tent_conversion import _delete_upload_if_rooted, sanitize_identifier
from backend.utils.encryption import encrypt_config, decrypt_config
from backend.services.tenant_manager import MultiTenantDBManager
from backend.data_mining.path_guard import db_path_error
from backend.utils.logger import logging

logger = logging.getLogger("sfa.tent_events")


class TentCRUD:
    @staticmethod
    async def create(
        db: Session, tent_data: Union[dict, BaseModel], actor_id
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
                actor and actor.role in (UserRole.SUPERADMIN, UserRole.ADMIN, UserRole.MANAGER)
            )
            if company and is_company_member and is_admin_role:
                limits = PLAN_LIMITS.get(company.plan, PLAN_LIMITS["free"])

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
                return 0

        # CSV uploads are converted into a durable SQLite database named after
        # the CSV. The tent row is created immediately with db_status
        # "converting" and the actual import runs in the background (see
        # convert_csv_in_background) so the HTTP request returns instantly
        # instead of blocking for minutes on a large file.
        is_csv = data.get("db_type") == DatabaseType.CSV.value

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

            if company:
                # Fast pre-conversion quota check on the raw CSV size so an
                # oversized file is rejected before a tent row is created. The
                # exact post-conversion check runs in the background worker.
                csv_size_mb = os.path.getsize(csv_real) / (1024 * 1024)
                if (float(company.total_storage_mb or 0.0) + csv_size_mb) > limits["storage_mb"]:
                    # The file can never be added under this plan, so don't
                    # leave an orphaned multi-GB upload behind.
                    _delete_upload_if_rooted(csv_real)
                    raise ValueError(
                        f"Storage limit reached. This CSV ({round(csv_size_mb, 2)}MB) would exceed "
                        f"your remaining quota of "
                        f"{round(limits['storage_mb'] - float(company.total_storage_mb or 0.0), 2)}MB."
                    )
                if (int(company.total_tables_count or 0) + 1) > limits["tables"]:
                    raise ValueError(
                        f"Table limit reached. This CSV would bring your total to "
                        f"{int(company.total_tables_count or 0) + 1}/{limits['tables']} tables."
                    )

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
            new_tent.db_status = "converting"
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

            if new_tent.db_type in (DatabaseType.SQLITE.value, DatabaseType.CSV.value):
                incoming_size_mb = res_data.get("total_size_mb", 0.0)
                if (company.total_storage_mb + incoming_size_mb) > limits["storage_mb"]:
                    raise ValueError(
                        f"Storage limit reached. This database ({incoming_size_mb}MB) would exceed "
                        f"your remaining quota of {round(limits['storage_mb'] - company.total_storage_mb, 2)}MB."
                    )

            new_tent.cached_schema = res_data
            new_tent.is_connected = True
            new_tent.last_synced = datetime.now(timezone.utc)

        if company:
            company.databases_count += 1
            company.total_tables_count += incoming_table_count

            if new_tent.db_type in (DatabaseType.SQLITE.value, DatabaseType.CSV.value):
                company.total_storage_mb += incoming_size_mb

            record_modification(
                db,
                TableName.COMPANIES,
                company.company_id,
                ActionType.UPDATE,
                actor_id,
                company_old_snapshot,
            )

        record_modification(
            db, TableName.TENTS, new_tent.db_id, ActionType.CREATE, actor_id, None
        )

        db.commit()
        db.refresh(new_tent)

        return new_tent

    @staticmethod
    def get_by_id(db: Session, db_id: int) -> Optional[TentDatabase]:
        return db.query(TentDatabase).filter(TentDatabase.db_id == db_id).first()

    @staticmethod
    def get_tents_by_company(
        db: Session,
        company_id: int,
        skip: int = 0,
        limit: int = 50,
    ) -> List[TentDatabase]:
        return (
            db.query(TentDatabase)
            .filter(TentDatabase.company_id == company_id)
            .order_by(desc(TentDatabase.db_created_at))
            .offset(skip)
            .limit(limit)
            .all()
        )

    @staticmethod
    def get_tents_list(db: Session, company_id: int) -> List[str]:
        tents = (
            db.query(TentDatabase)
            .filter(
                TentDatabase.company_id == company_id, TentDatabase.is_active == True
            )
            .all()
        )

        return [{"id": t.db_id, "name": t.db_name} for t in tents]

    @staticmethod
    def get_tables_schema(
        db: Session, company_id: int, selected_tent_ids: List[int]
    ) -> Dict[int, Dict[str, List[str]]]:

        if isinstance(selected_tent_ids, int):
            selected_tent_ids = [selected_tent_ids]

        tables_dict = {}

        tent_data = (
            db.query(TentDatabase)
            .filter(
                TentDatabase.company_id == company_id,
                TentDatabase.db_id.in_(selected_tent_ids),
                TentDatabase.is_active == True,
            )
            .all()
        )

        for tent in tent_data:
            schema_data = tent.cached_schema or {}
            tables_metadata = schema_data.get("tables", {})

            simplified_tables = {
                table_name: meta.get("columns", [])
                for table_name, meta in tables_metadata.items()
            }

            tables_dict[tent.db_id] = simplified_tables

        return tables_dict

    @staticmethod
    def get_by_name(db: Session, db_name: str):
        return db.query(TentDatabase).filter(TentDatabase.db_name == db_name).first()

    @staticmethod
    def get_by_name_and_company(db: Session, db_name: str, company_id: int):
        return (
            db.query(TentDatabase)
            .filter(TentDatabase.db_name == db_name, TentDatabase.company_id == company_id)
            .first()
        )

    @staticmethod
    def get_all(db: Session) -> List[TentDatabase]:
        return db.query(TentDatabase).join(Company).order_by(Company.company_name).all()

    @staticmethod
    def update(
        db: Session, db_id: int, updated_data: Union[dict, BaseModel], actor_id
    ) -> Optional[TentDatabase]:
        tent_record = TentCRUD.get_by_id(db, db_id)
        if tent_record:
            snapshot_before_update = get_current_snapshot(tent_record)
            data = to_dict(updated_data, for_update=True)

            data = TentCRUD._get_encrypt_config(data, company_id=tent_record.company_id)

            for key, value in data.items():
                if hasattr(tent_record, key):
                    setattr(tent_record, key, value)

            record_modification(
                db,
                TableName.TENTS,
                db_id,
                ActionType.UPDATE,
                actor_id,
                snapshot_before_update,
            )
            db.commit()
            db.refresh(tent_record)
        return tent_record

    @staticmethod
    async def delete(db: Session, db_id: int, actor_id: int) -> bool:
        from .company_events import CompanyCRUD  # Lazy Import

        tent_record = TentCRUD.get_by_id(db, db_id)
        if tent_record:
            if tent_record.company_id:
                company = CompanyCRUD.get_by_id(db, tent_record.company_id)
                if company:
                    company_old_snapshot = get_current_snapshot(company)

                    company.databases_count = max(0, company.databases_count - 1)
                    old_schema_data = tent_record.cached_schema or {}
                    tables_to_remove = old_schema_data.get("total_tables", 0)
                    company.total_tables_count = max(0, company.total_tables_count - tables_to_remove)

                    if tent_record.db_type in (DatabaseType.SQLITE.value, DatabaseType.CSV.value):
                        size_to_remove = old_schema_data.get("total_size_mb", 0.0)
                        company.total_storage_mb = max(0.0, company.total_storage_mb - size_to_remove)

                    record_modification(
                        db,
                        TableName.COMPANIES,
                        company.company_id,
                        ActionType.UPDATE,
                        actor_id,
                        company_old_snapshot,
                    )

            record_modification(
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
            db.commit()
            return True
        return False

    @staticmethod
    def _delete_uploaded_file(tent_record: TentDatabase) -> None:
        """Best-effort removal of the uploaded SQLite/CSV file on tent delete.

        Only files inside TENT_FILE_ROOT are ever touched; legacy paths that
        predate the upload feature are left alone.
        """
        if tent_record.db_type not in (DatabaseType.SQLITE.value, DatabaseType.CSV.value):
            return
        try:
            config = decrypt_config(tent_record.connection_config)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            return
        path = config.get("PATH") or config.get("path")
        if not path:
            return
        try:
            root = os.path.realpath(settings.TENT_FILE_ROOT)
            real = os.path.realpath(path)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            return
        if real.startswith(root + os.sep) and os.path.isfile(real):
            try:
                os.remove(real)
            except OSError as e:
                logger.warning(
                    "tent_events.delete_file_failed | path=%s error=%s", real, e
                )

    @staticmethod
    def _get_encrypt_config(data: dict, company_id: Optional[int] = None):
        if data.get("connection_config"):
            db_type = data.get("db_type")
            path = data["connection_config"].get("PATH") or data["connection_config"].get("path")
            if path:
                path_error = db_path_error(path, db_type, company_id=company_id)
                if path_error:
                    raise ValueError(f"Invalid database PATH: {path_error}")
            data["connection_config"] = encrypt_config(data["connection_config"])
        return data
