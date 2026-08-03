import asyncio
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query, File, UploadFile, status
from starlette.background import BackgroundTasks
from sqlalchemy.orm import Session
from typing import List
import sentry_sdk

from backend.services.tenant_manager import MultiTenantDBManager
from backend.utils.responses import create_response
from backend.utils.encryption import decrypt_config
from ..constants import DatabaseType, PLAN_LIMITS, CompanyPlan
from ..config import settings
from ..deps import get_db, get_current_active_user, check_admin_access, check_super_admin_access
from ..database.models import User
from ..database.schemas import TentCreate, TentOut, TentUpdate, DatabaseQueryRequest, CompanySummaryOut
from ..database.events import TentCRUD, CompanyCRUD, NotificationCRUD
from ..tasks.tent_conversion import csv_to_sqlite, sanitize_identifier, convert_csv_in_background
from ..utils.data_upload import save_data_file

router = APIRouter(prefix="/api/tents", tags=["Database Tents"])


def _company_upload_dir(company_id: int) -> Path:
    return Path(os.path.realpath(os.path.join(settings.TENT_FILE_ROOT, f"company_{company_id}")))


def _remaining_quota_bytes(company) -> int:
    limits = PLAN_LIMITS.get(company.plan, PLAN_LIMITS[CompanyPlan.FREE])
    remaining_mb = max(0.0, float(limits["storage_mb"]) - float(company.total_storage_mb or 0.0))
    return int(remaining_mb * 1024 * 1024)


@router.post("/upload")
async def upload_tent_file(
    db_type: DatabaseType = Query(...),
    file: UploadFile = File(...),
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    if db_type not in (DatabaseType.SQLITE, DatabaseType.CSV):
        raise HTTPException(status_code=400, detail="Uploads are only supported for SQLite and CSV databases.")
    if not current_user.company_id:
        raise HTTPException(status_code=400, detail="No company associated with this account.")

    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")

    path, size = await save_data_file(
        file, db_type, _company_upload_dir(company.company_id), _remaining_quota_bytes(company)
    )
    return create_response(
        True,
        data={"path": path, "size_mb": round(size / (1024 * 1024), 2)},
    )


@router.post("/{db_id}/replace-file")
async def replace_tent_file(
    db_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    if tent.db_type not in (DatabaseType.SQLITE, DatabaseType.CSV):
        raise HTTPException(status_code=400, detail="File replacement is only supported for SQLite and CSV databases.")

    # A pending/failed tent is reactivated once a valid file replaces it.
    was_pending = tent.db_status in ("converting", "error")

    company = CompanyCRUD.get_by_id(db, current_user.company_id)
    if not company:
        raise HTTPException(status_code=404, detail="Company not found.")

    old_config = {}
    old_path = ""
    try:
        old_config = decrypt_config(tent.connection_config)
        old_path = old_config.get("PATH") or old_config.get("path") or ""
    except Exception:
        old_path = ""

    old_schema = tent.cached_schema or {}
    old_size_mb = float(old_schema.get("total_size_mb", 0.0))
    old_tables = int(old_schema.get("total_tables", 0))
    old_size_bytes = int(old_size_mb * 1024 * 1024)
    if old_size_bytes <= 0 and old_path and os.path.isfile(old_path):
        old_size_bytes = os.path.getsize(old_path)

    quota_available = _remaining_quota_bytes(company) + old_size_bytes

    # The replacement may be either a SQLite file or a CSV. A CSV upload is
    # reconverted (in-request) into a fresh durable .db named after it.
    ext = Path(file.filename or "").suffix.lower()
    is_csv_upload = ext in (".csv", ".txt")
    file_type = DatabaseType.CSV.value if is_csv_upload else tent.db_type

    new_path, _new_size = await save_data_file(
        file, file_type, _company_upload_dir(company.company_id), quota_available
    )

    # Drop any cached connection BEFORE the file is overwritten so an open
    # sqlite handle can never lock the .db on disk (Windows).
    await MultiTenantDBManager.disconnect_tent(db_id)

    if is_csv_upload:
        uploaded_csv = new_path
        csv_real = os.path.realpath(uploaded_csv)
        company_dir = os.path.dirname(csv_real)
        csv_base = sanitize_identifier(os.path.splitext(os.path.basename(csv_real))[0])
        temp_db = os.path.join(company_dir, f".replace_{uuid.uuid4().hex}.db")

        result = csv_to_sqlite(
            csv_real,
            temp_db,
            delimiter=str(old_config.get("DELIMITER") or ","),
            encoding=str(old_config.get("ENCODING") or "utf-8"),
            has_header=bool(old_config.get("HEADER", True)),
        )
        if not result.get("success"):
            for cleanup in (temp_db, uploaded_csv):
                try:
                    if os.path.exists(cleanup):
                        os.remove(cleanup)
                except OSError:
                    pass
            raise HTTPException(status_code=400, detail=f"Failed to import CSV: {result.get('message')}")

        res_data = result.get("data", {})
        new_db_size_mb = float(res_data.get("total_size_mb", 0.0))
        limits = PLAN_LIMITS.get(company.plan, PLAN_LIMITS[CompanyPlan.FREE])
        if (float(company.total_storage_mb or 0.0) - old_size_mb + new_db_size_mb) > limits["storage_mb"]:
            for cleanup in (temp_db, uploaded_csv):
                try:
                    if os.path.exists(cleanup):
                        os.remove(cleanup)
                except OSError:
                    pass
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Storage limit reached. This database ({new_db_size_mb}MB) would exceed "
                    f"your remaining quota of {round(float(limits['storage_mb']) - float(company.total_storage_mb or 0.0), 2)}MB."
                ),
            )

        db_path = os.path.join(company_dir, f"{csv_base or 'csv_table'}.db")
        if os.path.exists(db_path) and os.path.realpath(db_path) != os.path.realpath(old_path):
            counter = 1
            while os.path.exists(db_path):
                db_path = os.path.join(company_dir, f"{csv_base}_{counter}.db")
                counter += 1
        os.replace(temp_db, db_path)
        try:
            os.remove(csv_real)
        except OSError:
            pass

        new_path = db_path
        new_schema = res_data
    else:
        new_schema = None

    tent = TentCRUD.update(db, db_id, {"connection_config": {**old_config, "PATH": new_path}}, actor_id=current_user.user_id)
    db.refresh(company)

    if new_schema is None:
        schema_response = await MultiTenantDBManager.get_schema_for_tent(tent)
        if schema_response.get("success"):
            new_schema = schema_response.get("data", {})
        else:
            tent.is_connected = False
            new_schema = {}

    new_tables = int(new_schema.get("total_tables", 0))
    new_size_mb = float(new_schema.get("total_size_mb", 0.0))
    company.total_storage_mb = max(0.0, round(float(company.total_storage_mb or 0.0) - old_size_mb + new_size_mb, 2))
    if new_schema:
        tent.cached_schema = new_schema
        tent.is_connected = True
        tent.db_status = "ready"
        if was_pending:
            tent.is_active = True
        tent.last_synced = datetime.now(timezone.utc)
    company.total_tables_count = max(0, int(company.total_tables_count or 0) - old_tables + new_tables)

    db.commit()

    if old_path and old_path != new_path:
        root = os.path.realpath(settings.TENT_FILE_ROOT)
        old_real = os.path.realpath(old_path)
        if old_real.startswith(root + os.sep) and os.path.isfile(old_real):
            try:
                os.remove(old_real)
            except OSError:
                pass

    return create_response(True, "Database file updated successfully.")


@router.get("/types")
async def get_database_types():
    return {"types": MultiTenantDBManager.get_supported_types()}


@router.post("/test")
async def test_connection(
    request: TentCreate,
    current_user: User = Depends(check_admin_access),
):
    return MultiTenantDBManager.test_connection_with_config(
        request.db_type, request.connection_config, company_id=current_user.company_id
    )


@router.post("/", response_model=TentOut)
async def create_tent(
    request: TentCreate,
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
    background_tasks: BackgroundTasks = BackgroundTasks(),
):
    request.company_id = current_user.company_id
    try:
        tent = await TentCRUD.create(db, request, actor_id=current_user.user_id)
        # CSV conversion runs after the response is sent (in a threadpool) so
        # a large file never holds the HTTP request — the frontend polls the
        # tent's db_status ("converting" -> "ready").
        if tent is not None and tent.db_status == "converting":
            background_tasks.add_task(convert_csv_in_background, tent.db_id)
        return tent
    except ValueError as e:
        db.rollback()
        if "limit" in str(e).lower():
            company = CompanyCRUD.get_by_id(db, current_user.company_id)
            if company:
                NotificationCRUD.create_with_dedup(
                    db,
                    message=f"Company '{company.company_name}' hit a plan limit: {e}",
                    level="warning",
                    source="plan",
                    details=str(e),
                    entity_id=company.company_id,
                )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except Exception as e:
        sentry_sdk.capture_exception(e)
        raise HTTPException(status_code=500, detail="Internal Server Error")


@router.get("/", response_model=List[TentOut])
async def list_tents(
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    tents = TentCRUD.get_tents_by_company(db, current_user.company_id)
    return tents


@router.get("/summary", response_model=List[CompanySummaryOut])
async def get_global_tent_summary(
    current_user: User = Depends(check_super_admin_access),
    db: Session = Depends(get_db),
):
    return CompanyCRUD.get_companies_summary(db)


@router.get("/{db_id}/schema")
async def get_tent_schema(
    db_id: int,
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")

    result = await MultiTenantDBManager.get_schema_for_tent(tent)
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["message"])

    return result


@router.post("/{db_id}/refresh-schema")
async def refresh_tent_schema(
    db_id: int,
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Tent not found.")
    if tent.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")

    schema_response = await MultiTenantDBManager.get_schema_for_tent(tent)
    if not schema_response.get("success"):
        tent.is_connected = False
        tent.is_active = False
        NotificationCRUD.create_with_dedup(
            db,
            message=f"Database '{tent.db_name}' failed schema refresh and was deactivated.",
            level="error",
            source="tent",
            details=schema_response.get("message", "Schema refresh failed."),
            entity_id=db_id,
        )
        db.commit()
        raise HTTPException(status_code=400, detail=schema_response.get("message", "Schema refresh failed."))

    tent.cached_schema = schema_response.get("data", {})
    tent.is_connected = True
    tent.last_synced = datetime.now(timezone.utc)
    db.commit()

    return create_response(True, data={"schema": tent.cached_schema})


@router.get("/{db_id}/check")
async def check_tent_connection(
    db_id: int,
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")

    manager = await MultiTenantDBManager.get_manager_for_tent(tent)
    is_connected = bool(manager and manager.is_connected)

    if tent.is_connected != is_connected:
        tent.is_connected = is_connected
        db.commit()
    if not is_connected and tent.is_active:
        tent.is_active = False
        db.commit()

    if not is_connected:
        NotificationCRUD.create_with_dedup(
            db,
            message=f"Database '{tent.db_name}' is not reachable.",
            level="error",
            source="tent",
            details="Connection check failed.",
            entity_id=tent.db_id,
        )

    return {"db_id": db_id, "is_connected": is_connected}


@router.post("/check-all")
async def check_all_connections(
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    tents = TentCRUD.get_tents_by_company(db, current_user.company_id)
    if not tents:
        return {"results": [], "summary": "No databases found."}

    async def check_one(tent):
        try:
            manager = await MultiTenantDBManager.get_manager_for_tent(tent)
            is_connected = bool(manager and manager.is_connected)
            if tent.is_connected != is_connected:
                tent.is_connected = is_connected
            if not is_connected and tent.is_active:
                tent.is_active = False
            if not is_connected:
                NotificationCRUD.create_with_dedup(
                    db,
                    message=f"Database '{tent.db_name}' is not reachable.",
                    level="error",
                    source="tent",
                    details="Connection check failed.",
                    entity_id=tent.db_id,
                )
            return {"db_id": tent.db_id, "db_name": tent.db_name, "is_connected": is_connected}
        except Exception:
            if tent.is_active:
                tent.is_active = False
            tent.is_connected = False
            NotificationCRUD.create_with_dedup(
                db,
                message=f"Database '{tent.db_name}' is not reachable.",
                level="error",
                source="tent",
                details="Connection check raised an error.",
                entity_id=tent.db_id,
            )
            return {"db_id": tent.db_id, "db_name": tent.db_name, "is_connected": False}

    results = await asyncio.gather(*[check_one(t) for t in tents], return_exceptions=True)
    db.commit()

    final = []
    for r in results:
        if isinstance(r, dict):
            final.append(r)

    connected = sum(1 for r in final if r.get("is_connected"))
    return {"results": final, "summary": f"{connected}/{len(tents)} databases connected"}


@router.patch("/{db_id}", response_model=TentOut)
async def update_tent(
    db_id: int,
    request: TentUpdate,
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    if request.is_active is True and not tent.is_connected:
        raise HTTPException(status_code=400, detail="Cannot activate a database that is not connected. Fix the connection first.")
    if request.db_name is not None and request.db_name != tent.db_name:
        existing = TentCRUD.get_by_name_and_company(db, request.db_name, current_user.company_id)
        if existing:
            raise HTTPException(status_code=400, detail=f"A database with the name '{request.db_name}' already exists.")
    if request.connection_config is not None:
        await MultiTenantDBManager.disconnect_tent(db_id)
    return TentCRUD.update(db, db_id, request, actor_id=current_user.user_id)


@router.post("/query")
async def execute_query(
    request: DatabaseQueryRequest,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    tent = TentCRUD.get_by_id(db, request.db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    if tent.db_type == DatabaseType.MONGODB and (
        "$where" in request.query or "$expr" in request.query or "$function" in request.query
    ):
        raise HTTPException(status_code=400, detail="This query operator is not allowed.")
    result = await MultiTenantDBManager.execute_query_for_tent(tent, request.query)
    if not result["success"]:
        raise HTTPException(status_code=400, detail=result.get("message", "Query failed."))
    return result


@router.delete("/{db_id}")
async def delete_tent(
    db_id: int,
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    tent = TentCRUD.get_by_id(db, db_id)
    if not tent:
        raise HTTPException(status_code=404, detail="Database not found.")
    if tent.company_id != current_user.company_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    success = await TentCRUD.delete(db, db_id, actor_id=current_user.user_id)
    return {"success": success, "message": "Database connection removed."}
