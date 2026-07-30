import asyncio
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List
import sentry_sdk

from backend.services.tenant_manager import MultiTenantDBManager
from backend.utils.responses import create_response
from ..deps import get_db, get_current_active_user, check_admin_access, check_super_admin_access
from ..database.models import User
from ..database.schemas import TentCreate, TentOut, TentUpdate, DatabaseQueryRequest, CompanySummaryOut
from ..database.events import TentCRUD, CompanyCRUD

router = APIRouter(prefix="/api/tents", tags=["Database Tents"])


@router.get("/types")
async def get_database_types():
    return {"types": MultiTenantDBManager.get_supported_types()}


@router.post("/test")
async def test_connection(
    request: TentCreate,
    current_user: User = Depends(check_admin_access),
):
    return MultiTenantDBManager.test_connection_with_config(request.db_type, request.connection_config)


@router.post("/", response_model=TentOut)
async def create_tent(
    request: TentCreate,
    current_user: User = Depends(check_admin_access),
    db: Session = Depends(get_db),
):
    request.company_id = current_user.company_id
    try:
        return await TentCRUD.create(db, request, actor_id=current_user.user_id)
    except ValueError as e:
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
        tent.is_connected = False
        tent.is_active = False
        db.commit()
        raise HTTPException(status_code=400, detail=result["message"])

    tent.is_connected = True
    tent.last_synced = tent.last_synced or tent.last_synced
    db.commit()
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
            return {"db_id": tent.db_id, "db_name": tent.db_name, "is_connected": is_connected}
        except Exception:
            if tent.is_active:
                tent.is_active = False
            tent.is_connected = False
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
