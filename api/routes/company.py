from fastapi import APIRouter, HTTPException

from ..deps import CurrentUser, DbSession, RequiredCompany
from ..database.schemas import CompanyOut
from ..database.events import CompanyCRUD
from ..utils.image_store import image_response

router = APIRouter(prefix="/api/company", tags=["Company"])


@router.get("/info", response_model=CompanyOut)
async def get_company_info(
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    return current_company


@router.get("/logo")
async def get_company_logo(
    current_user: CurrentUser,
    current_company: RequiredCompany,
    db: DbSession,
):
    if not current_company.logo:
        raise HTTPException(status_code=404, detail="No logo.")
    return image_response(current_company.logo)
