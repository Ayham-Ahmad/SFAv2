from sqlalchemy.orm import Session
from sqlalchemy import func
from datetime import datetime, timezone
from typing import Union, Optional, List
from pydantic import BaseModel

from ..models import User
from ...utils.modify_helpers import get_current_snapshot
from .modify_events import ModificationCRUD
from ...constants import TableName, ActionType, UserRole
from ...plans import get_plan_limits
from ...utils import to_dict
from ...security import get_password_hash


class UserCRUD:
    @staticmethod
    def create(db: Session, user_data: Union[dict, BaseModel], actor_id) -> User:
        from .company_events import CompanyCRUD  # Lazy Import

        data = to_dict(user_data)

        if "username" in data and UserCRUD.get_by_username(db, data["username"]):
            raise ValueError("Username already taken.")
        if "email" in data and UserCRUD.get_by_email(db, data["email"]):
            raise ValueError("Email already registered.")

        if "password" in data:
            plain_password = data.pop("password")
            data["hashed_password"] = get_password_hash(plain_password)

        if data.get("company_id"):
            company = CompanyCRUD.get_by_id(db, data["company_id"])
            if company:
                limit = get_plan_limits(company.plan)["managers"]
                if company.managers_count >= limit:
                    raise ValueError(
                        f"Manager limit reached for {company.plan} plan ({limit})."
                    )

        new_user = User(**data)
        db.add(new_user)
        db.flush()

        if new_user.company_id:
            company = CompanyCRUD.get_by_id(db, new_user.company_id)
            if company:
                company_old_snapshot = get_current_snapshot(company)
                company.managers_count += 1
                ModificationCRUD.record_modification(
                    db, TableName.COMPANIES, company.company_id,
                    ActionType.UPDATE, actor_id, company_old_snapshot,
                )

        ModificationCRUD.record_modification(
            db, TableName.USERS, new_user.user_id, ActionType.CREATE, actor_id, None
        )

        db.commit()
        db.refresh(new_user)
        return new_user

    @staticmethod
    def get_by_id(db: Session, user_id: int) -> Optional[User]:
        return db.query(User).filter(User.user_id == user_id).first()

    @staticmethod
    def get_by_username(db: Session, username: str) -> Optional[User]:
        return db.query(User).filter(User.username == username).first()

    @staticmethod
    def get_by_email(db: Session, email: str) -> Optional[User]:
        return db.query(User).filter(User.email == email).first()

    @staticmethod
    def get_by_reset_token(db: Session, token: str) -> Optional[User]:
        return db.query(User).filter(User.reset_token == token).first()

    @staticmethod
    def get_all(db: Session) -> List[User]:
        return (
            db.query(User)
            .order_by(User.user_id)
            .all()
        )

    @staticmethod
    def get_all_active_count(db: Session) -> int:
        return (
            db.query(func.count(User.user_id))
            .filter(User.is_active.is_(True))
            .scalar()
        )
    
    @staticmethod
    def get_all_by_company(db: Session, company_id: int) -> List[User]:
        return (
            db.query(User)
            .filter(User.company_id == company_id)
            .order_by(User.user_created_at.desc())
            .all()
        )

    @staticmethod
    def get_admins(db: Session) -> List[User]:
        return (
            db.query(User)
            .filter(User.role == UserRole.ADMIN)
            .order_by(User.user_id)
            .all()
        )

    @staticmethod
    def get_admin_by_company_id(db: Session, company_id: int) -> User:
        return db.query(User).filter(User.company_id == company_id).first()

    @staticmethod
    def update_last_login(db: Session, user: User):
        user.last_login = datetime.now(timezone.utc)
        db.commit()
        db.refresh(user)

    @staticmethod
    def mark_chat_cleared(db: Session, user_id: int) -> Optional[User]:
        user = UserCRUD.get_by_id(db, user_id)
        if user:
            user.chat_cleared_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(user)
        return user

    @staticmethod
    def set_password_reset_token(db: Session, user: User, token: str, expire: datetime):
        user.reset_token = token
        user.reset_token_expires = expire
        db.commit()
        db.refresh(user)
        return user

    @staticmethod
    def clear_reset_token(db: Session, user: User):
        user.reset_token         = None
        user.reset_token_expires = None
        db.commit()

    @staticmethod
    def is_reset_token_valid(user: User, token: str) -> bool:
        if user.reset_token != token:
            return False
        if not user.reset_token_expires:
            return False
        if datetime.now(timezone.utc) > user.reset_token_expires:
            return False
        return True

    @staticmethod
    def update(db: Session, user_id: int, updated_data: Union[dict, BaseModel], actor_id) -> Optional[User]:
        user_record = UserCRUD.get_by_id(db, user_id)
        if user_record:
            snapshot_before_update = get_current_snapshot(user_record)
            data = to_dict(updated_data, for_update=True)
            
            if "password" in data:
                data["hashed_password"] = get_password_hash(data.pop("password"))

            for key, value in data.items():
                if hasattr(user_record, key):
                    setattr(user_record, key, value)

            ModificationCRUD.record_modification(
                db, TableName.USERS, user_id,
                ActionType.UPDATE, actor_id, snapshot_before_update,
            )

            db.commit()
            db.refresh(user_record)
        return user_record

    @staticmethod
    def delete(db: Session, user_id: int, actor_id) -> bool:
        from .company_events import CompanyCRUD  # Lazy Import
        from .graphs_events import GraphsCRUD  # Lazy Import

        user_record = UserCRUD.get_by_id(db, user_id)
        if user_record:
            last_snapshot_before_delete = get_current_snapshot(user_record)

            if user_record.company_id:
                company = CompanyCRUD.get_by_id(db, user_record.company_id)
                if company:
                    company_old_snapshot = get_current_snapshot(company)
                    company.managers_count -= 1
                    ModificationCRUD.record_modification(
                        db, TableName.COMPANIES, company.company_id,
                        ActionType.UPDATE, actor_id, company_old_snapshot,
                    )

            ModificationCRUD.record_modification(
                db, TableName.USERS, user_id,
                ActionType.DELETE, actor_id, last_snapshot_before_delete,
            )

            GraphsCRUD.delete_all_by_user(db, user_id)
            db.delete(user_record)
            db.commit()
            return True
        return False
