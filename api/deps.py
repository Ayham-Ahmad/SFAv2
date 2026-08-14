from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy.orm import Session

from .constants import UserRole
from .database.database import session_scope
from .database.events import CompanyCRUD, SessionCRUD, UserCRUD
from .database.models import Company, User
from .security import decode_access_token
from .utils.csrf import SESSION_COOKIE


def get_db():
    with session_scope() as db:
        yield db


DbSession = Annotated[Session, Depends(get_db)]


async def get_current_user(
    db: DbSession,
    token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> User:
    exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token:
        raise exc
    payload = decode_access_token(token)
    if not payload:
        raise exc
    username: str = payload.get("sub")
    if not username:
        raise exc

    user = UserCRUD.get_by_username(db, username)
    if not user:
        raise exc

    session_id: int | None = payload.get("sid")
    if session_id is not None:
        session = SessionCRUD.get_by_id(db, session_id)
        if not session or not session.is_active or session.user_id != user.user_id:
            raise exc
    return user


async def get_current_active_user(current_user: Annotated[User, Depends(get_current_user)]):
    if not current_user.is_active:
        raise HTTPException(status_code=400, detail="Inactive user")
    return current_user


CurrentUser = Annotated[User, Depends(get_current_active_user)]


def require_roles(*roles: UserRole):
    "for each role based to this function, it will check if the current is one of it"
    async def dependency(current_user: CurrentUser) -> User:
        if current_user.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Special access required.")
        return current_user
    return dependency


SuperAdminUser = Annotated[User, Depends(require_roles(UserRole.SUPERADMIN))]
AdminSuperAdminUser = Annotated[User, Depends(require_roles(UserRole.SUPERADMIN, UserRole.ADMIN))]


def get_current_company( db: DbSession, current_user: CurrentUser) -> Company | None:
    "just get the company of the user"
    if not current_user.company_id:
        return None
    return CompanyCRUD.get_by_id(db, current_user.company_id)


def get_required_company(company: Annotated[Company | None, Depends(get_current_company)]) -> Company:
    "just make sure that the company is real"
    if not company:
        raise HTTPException(status_code=404, detail="Company not found")
    return company


RequiredCompany = Annotated[Company, Depends(get_required_company)]