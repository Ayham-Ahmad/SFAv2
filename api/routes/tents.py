import asyncio
import os
import uuid
from pathlib import Path

import sentry_sdk
from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Query, UploadFile, status

from backend.services.tenant_manager import MultiTenantDBManager
from backend.utils.encryption import decrypt_config
from backend.utils.logger import logging
from backend.utils.responses import create_response

from ..config import get_tent_root
from ..constants import (
    DatabaseType,
    NotificationLevel,
    NotificationScope,
    NotificationSource,
    TentStatus,
)
from ..database.events import (
    CompanyCRUD,
    SystemNotificationCRUD,
    TentCRUD,
)
from ..database.schemas import TentCreate, TentOut, TentUpdate
from ..deps import AdminSuperAdminUser, DbSession, RequiredCompany
from ..plans import get_plan_limits
from ..tasks.tent_conversion import (
    convert_csv_in_background,
    convert_excel_in_background,
    csv_to_sqlite,
    excel_to_sqlite,
    sanitize_identifier,
)
from ..utils.data_upload import UPLOAD_DB_TYPES, save_data_file

router = APIRouter(prefix="/api/tents", tags=["Database Tents"])

logger = logging.getLogger("sfa.tents")


def _company_upload_dir(company_id: int) -> Path:
    return Path(os.path.join(get_tent_root(), f"company_{company_id}"))


def _remaining_quota_bytes(company) -> int:
    limits = get_plan_limits(company.plan)
    remaining_mb = max(0.0, float(limits["storage_mb"]) - float(company.total_storage_mb or 0.0))
    return int(remaining_mb * 1024 * 1024)


def _cleanup_files(*paths: str) -> None:
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


def _convert_upload_to_sqlite(
    uploaded_path: str,
    old_path: str,
    old_config: dict,
    old_size_mb: float,
    company,
    convert_fn,
    label: str,
    default_base: str,
    **convert_kwargs,
) -> tuple[str, dict]:
    """Convert an uploaded CSV/Excel into a durable .db, checking quotas.

    Returns (db_path, schema_data).  Raises HTTPException on failure.
    """
    real = os.path.realpath(uploaded_path)
    company_dir = os.path.dirname(real)
    base = sanitize_identifier(os.path.splitext(os.path.basename(real))[0])
    temp_db = os.path.join(company_dir, f".replace_{uuid.uuid4().hex}.db")

    if label == "CSV":
        result = convert_fn(
            real, temp_db,
            delimiter=str(old_config.get("DELIMITER") or ","),
            encoding=str(old_config.get("ENCODING") or "utf-8"),
            has_header=bool(old_config.get("HEADER", True)),
        )
    else:
        result = convert_fn(real, temp_db)

    if not result.get("success"):
        _cleanup_files(temp_db, uploaded_path)
        raise HTTPException(status_code=400, detail=f"Failed to import {label}: {result.get('message')}")

    res_data = result.get("data", {})
    new_db_size_mb = float(res_data.get("total_size_mb", 0.0))
    limits = get_plan_limits(company.plan)
    if (float(company.total_storage_mb or 0.0) - old_size_mb + new_db_size_mb) > limits["storage_mb"]:
        _cleanup_files(temp_db, uploaded_path)
        raise HTTPException(
            status_code=400,
            detail=(
                f"Storage limit reached. This database ({new_db_size_mb}MB) would exceed "
                f"your remaining quota of {round(float(limits['storage_mb']) - float(company.total_storage_mb or 0.0), 2)}MB."
            ),
        )

    db_path = os.path.join(company_dir, f"{base or default_base}.db")
    if os.path.exists(db_path) and os.path.realpath(db_path) != os.path.realpath(old_path):
        counter = 1
        while os.path.exists(db_path):
            db_path = os.path.join(company_dir, f"{base}_{counter}.db")
            counter += 1
    os.replace(temp_db, db_path)
    try:
        os.remove(real)
    except OSError:
        pass

    return db_path, res_data


@router.post("/upload")
async def upload_tent_file(
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
    db_type: DatabaseType = Query(...),
    file: UploadFile = File(...),
):
    if db_type not in UPLOAD_DB_TYPES:
        raise HTTPException(status_code=400, detail="Uploads are only supported for SQLite, CSV, and Excel databases.")

    # CSV and Excel uploads are converted to SQLite, so the raw file is gated
    # on the estimated size after converting to a sqlite db (~1.3x the text:
    # SQLite stores TEXT values raw with no compression, plus row/page overhead).
    # SQLite uploads are the final artifact, so they use the exact plan quota.
    if db_type in (DatabaseType.CSV, DatabaseType.EXCEL):
        max_bytes = int(_remaining_quota_bytes(current_company) * 1000 // 1300)
    else:
        max_bytes = _remaining_quota_bytes(current_company)

    path, size = await save_data_file(
        file, db_type, _company_upload_dir(current_company.company_id), max_bytes
    )
    return create_response(
        True,
        data={"path": path, "size_mb": round(size / (1024 * 1024), 2)},
    )


@router.post("/{db_id}/replace-file")
async def replace_tent_file(
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
    db_id: int,
    file: UploadFile = File(...),
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_company.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    if tent.db_type not in UPLOAD_DB_TYPES:
        raise HTTPException(status_code=400, detail="File replacement is only supported for SQLite, CSV, and Excel databases.")

    # A pending/failed tent is reactivated once a valid file replaces it.
    was_pending = tent.db_status in (TentStatus.CONVERTING, TentStatus.ERROR)

    old_config = {}
    old_path = ""
    try:
        old_config = decrypt_config(tent.connection_config)
        old_path = old_config.get("PATH") or old_config.get("path") or ""
    except (TypeError, ValueError):
        old_path = ""

    old_schema = tent.cached_schema or {}
    old_size_mb = float(old_schema.get("total_size_mb", 0.0))
    old_tables = int(old_schema.get("total_tables", 0))
    old_size_bytes = int(old_size_mb * 1024 * 1024)
    if old_size_bytes <= 0 and old_path and os.path.isfile(old_path):
        old_size_bytes = os.path.getsize(old_path)

    quota_available = _remaining_quota_bytes(current_company) + old_size_bytes

    # The replacement may be a SQLite file, a CSV, or an Excel file.
    # CSV and Excel uploads are reconverted (in-request) into a fresh durable
    # .db named after the uploaded file.
    ext = Path(file.filename or "").suffix.lower()
    is_csv_upload = ext in (".csv", ".txt")
    is_excel_upload = ext in (".xlsx", ".xls", ".xlsm")
    file_type = tent.db_type
    if is_csv_upload:
        file_type = DatabaseType.CSV.value
    elif is_excel_upload:
        file_type = DatabaseType.EXCEL.value

    if is_csv_upload or is_excel_upload:
        # Estimated size after converting to a sqlite db (~1.3x the text).
        max_bytes = int(quota_available * 1000 // 1300)
    else:
        max_bytes = quota_available

    new_path, _new_size = await save_data_file(
        file, file_type, _company_upload_dir(current_company.company_id), max_bytes
    )

    # Drop any cached connection BEFORE the file is overwritten so an open
    # sqlite handle can never lock the .db on disk (Windows).
    await MultiTenantDBManager.disconnect_tent(db_id)

    if is_csv_upload:
        new_path, new_schema = _convert_upload_to_sqlite(
            new_path, old_path, old_config, old_size_mb,
            current_company, csv_to_sqlite, "CSV", "csv_table",
        )
    elif is_excel_upload:
        new_path, new_schema = _convert_upload_to_sqlite(
            new_path, old_path, old_config, old_size_mb,
            current_company, excel_to_sqlite, "Excel", "excel_table",
        )
    else:
        new_schema = None

    if new_schema is None:
        schema_response = await MultiTenantDBManager.get_schema_for_tent(tent)
        if schema_response.get("success"):
            new_schema = schema_response.get("data", {})
        else:
            new_schema = {}

    TentCRUD.apply_upload_result(
        db, tent, current_company,
        connection_config={**old_config, "PATH": new_path},
        new_schema=new_schema,
        was_pending=was_pending,
        actor_id=current_user.user_id,
    )

    if old_path and old_path != new_path:
        root = get_tent_root()
        old_real = os.path.realpath(old_path)
        if old_real.startswith(root + os.sep) and os.path.isfile(old_real):
            try:
                os.remove(old_real)
            except OSError:
                pass

    return create_response(True, "Database file updated successfully.")


@router.post("/test")
async def test_connection(
    request: TentCreate,
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
):
    return MultiTenantDBManager.test_connection_with_config(
        request.db_type, request.connection_config, company_id=current_company.company_id
    )


@router.post("/", response_model=TentOut)
async def create_tent(
    request: TentCreate,
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
    background_tasks: BackgroundTasks,
):
    request.company_id = current_company.company_id
    try:
        tent = await TentCRUD.create(db, request, actor_id=current_user.user_id)
        # CSV/Excel conversions run after the response is sent (in a threadpool)
        # so a large file never holds the HTTP request — the frontend polls the
        # tent's db_status ("converting" -> "ready").
        if tent is not None and tent.db_status == TentStatus.CONVERTING:
            original_type = request.db_type
            if original_type == DatabaseType.EXCEL:
                background_tasks.add_task(convert_excel_in_background, tent.db_id)
            else:
                background_tasks.add_task(convert_csv_in_background, tent.db_id)
        return tent
    except ValueError as e:
        db.rollback()
        if "limit" in str(e).lower():
            SystemNotificationCRUD.create_with_dedup(
                db,
                message=f"Company '{current_company.company_name}' hit a plan limit: {e}",
                level=NotificationLevel.WARNING,
                source=NotificationSource.PLAN,
                details=str(e),
                entity_id=current_company.company_id,
                scope=NotificationScope.USER,
                recipient_id=current_user.user_id,
            )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except Exception as e:
        sentry_sdk.capture_exception(e)
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/", response_model=list[TentOut])
async def list_tents(
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    tents = TentCRUD.get_tents_by_company(db, current_company.company_id)
    return tents


@router.post("/{db_id}/refresh-schema")
async def refresh_tent_schema(
    db_id: int,
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Tent not found.")
    if tent.company_id != current_company.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")

    schema_response = await MultiTenantDBManager.get_schema_for_tent(tent)
    if not schema_response.get("success"):
        TentCRUD.set_connect_by_id(db, tent, is_connected=False, is_active=False)
        raise HTTPException(status_code=400, detail=schema_response.get("message", "Schema refresh failed."))

    old_schema = tent.cached_schema or {}
    new_schema = schema_response.get("data", {})
    if new_schema != old_schema:
        CompanyCRUD.update_company_tents_count_and_size(
            db, tent, new_schema, current_user.user_id
        )
    TentCRUD.set_schema_by_id(db, tent, new_schema)

    if not tent.is_active:
        return create_response(
            True,
            data={
                "schema": tent.cached_schema,
                "empty": True,
                "message": "Database is empty. Please add data and refresh the schema again.",
            },
        )

    return create_response(True, data={"schema": tent.cached_schema})


async def _verify_tent_emptiness(tent, db) -> bool:
    """Best-effort fresh-schema check that deactivates a tent whose database
    has no tables.

    Runs automatically during connection checks (no manual schema refresh), so
    an emptied database is never left active and unusable. Company table/size
    counters are left for the explicit refresh/activate flows to reconcile.
    Returns True when a fresh schema was fetched.
    """
    try:
        schema_response = await MultiTenantDBManager.get_schema_for_tent(tent)
    except Exception:
        logger.debug("_verify_tent_emptiness | probe failed for tent %s", tent.db_id, exc_info=True)
        return False
    if not schema_response.get("success"):
        return False
    new_schema = schema_response.get("data", {}) or {}
    TentCRUD.set_schema_by_id(db, tent, new_schema)
    return True


@router.get("/{db_id}/check")
async def check_tent_connection(
    db_id: int,
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_company.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")

    is_connected = await MultiTenantDBManager.probe_connection(tent)
    TentCRUD.set_connect_by_id(
        db, tent, is_connected=is_connected,
        is_active=False if not is_connected else None,
    )

    # Reachable sources are verified immediately (without a manual refresh) so
    # an emptied database is deactivated as soon as it is checked.
    if is_connected and tent.is_active:
        await _verify_tent_emptiness(tent, db)

    return {"db_id": db_id, "is_connected": is_connected}


@router.post("/check-all")
async def check_all_connections(
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    tents = TentCRUD.get_tents_by_company(db, current_company.company_id)
    if not tents:
        return {"results": [], "summary": "No databases found."}

    async def check_one(tent):
        try:
            is_connected = await MultiTenantDBManager.probe_connection(tent)
            TentCRUD.set_connect_by_id(
                db, tent, is_connected=is_connected,
                is_active=False if not is_connected else None,
            )
            return {"db_id": tent.db_id, "db_name": tent.db_name, "is_connected": is_connected}
        except Exception:
            logger.debug("check_all_connections | tent %s probe failed", tent.db_id, exc_info=True)
            TentCRUD.set_connect_by_id(db, tent, is_connected=False, is_active=False)
            return {"db_id": tent.db_id, "db_name": tent.db_name, "is_connected": False}

    results = await asyncio.gather(*[check_one(t) for t in tents], return_exceptions=True)

    final = []
    for r in results:
        if isinstance(r, dict):
            final.append(r)

    # Verify reachable active tents sequentially — deactivates any whose
    # database is now empty without requiring a manual schema refresh. (Run
    # after the parallel connection check to avoid concurrent commits on one
    # session.)
    connected_ids = {r.get("db_id") for r in final if r.get("is_connected")}
    for tent in tents:
        if tent.db_id in connected_ids and tent.is_active:
            await _verify_tent_emptiness(tent, db)

    connected = sum(1 for r in final if r.get("is_connected"))
    return {"results": final, "summary": f"{connected}/{len(tents)} databases connected"}


@router.patch("/{db_id}", response_model=TentOut)
async def update_tent(
    db_id: int,
    request: TentUpdate,
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_company.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    if request.is_active is True and not tent.is_connected:
        raise HTTPException(status_code=400, detail="Cannot activate a database that is not connected. Fix the connection first.")
    if request.is_active is True and TentCRUD.table_count(tent) == 0:
        raise HTTPException(status_code=400, detail="Cannot activate a database with no tables. Add tables and refresh the schema first.")
    if request.db_name is not None and request.db_name != tent.db_name:
        existing = TentCRUD.get_by_name_and_company(db, request.db_name, current_company.company_id)
        if existing:
            raise HTTPException(status_code=400, detail=f"A database with the name '{request.db_name}' already exists.")
    if request.connection_config is not None:
        await MultiTenantDBManager.disconnect_tent(db_id)
    tent = TentCRUD.update(db, db_id, request, actor_id=current_user.user_id)
    if tent and request.connection_config is not None:
        schema_response = await MultiTenantDBManager.get_schema_for_tent(tent)
        if schema_response.get("success"):
            new_schema = schema_response.get("data", {})
            CompanyCRUD.update_company_tents_count_and_size(
                db, tent, new_schema, actor_id=current_user.user_id
            )
            TentCRUD.set_schema_by_id(db, tent, new_schema)
        else:
            TentCRUD.set_connect_by_id(db, tent, is_connected=False)
    return tent


@router.delete("/{db_id}")
async def delete_tent(
    db_id: int,
    current_user: AdminSuperAdminUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_company.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    success = await TentCRUD.delete(db, db_id, actor_id=current_user.user_id)
    return {"success": success, "message": "Database connection removed."}
