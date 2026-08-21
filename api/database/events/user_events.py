import logging
from datetime import datetime, timezone

import sentry_sdk
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from ...constants import ActionType, TableName
from ...plans import get_plan_limits
from ...security import get_password_hash
from ...utils import to_dict
from ...utils.modify_helpers import get_current_snapshot
from ..models import User
from .modify_events import ModificationCRUD

logger = logging.getLogger("sfa.user_events")


class UserCRUD:
    @staticmethod
    def create(db: Session, user_data: dict | BaseModel, actor_id) -> User:
        from .company_events import CompanyCRUD  # Lazy Import

        data = to_dict(user_data)

        if "username" in data and UserCRUD.get_by_username(db, data["username"]):
            raise ValueError("Username already taken.")
        if "email" in data and UserCRUD.get_by_email(db, data["email"]):
            raise ValueError("Email already registered.")

        if "password" in data:
            plain_password = data.pop("password")
            data["hashed_password"] = get_password_hash(plain_password)

        company = None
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

        try:
            db.commit()
            db.refresh(new_user)
        except Exception as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("UserCRUD.create failed: %s", e)
            raise
        return new_user

    @staticmethod
    def get_by_id(db: Session, user_id: int) -> User | None:
        return db.query(User).filter(User.user_id == user_id).first()

    @staticmethod
    def get_by_username(db: Session, username: str) -> User | None:
        return db.query(User).filter(User.username == username).first()

    @staticmethod
    def get_by_email(db: Session, email: str) -> User | None:
        return db.query(User).filter(User.email == email).first()

    @staticmethod
    def get_by_reset_token(db: Session, token: str) -> User | None:
        return db.query(User).filter(User.reset_token == token).first()

    @staticmethod
    def get_all(db: Session) -> list[User]:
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
    def get_all_by_company(db: Session, company_id: int) -> list[User]:
        return (
            db.query(User)
            .filter(User.company_id == company_id)
            .order_by(User.user_created_at.desc())
            .all()
        )

    @staticmethod
    def update_last_login(db: Session, user: User):
        user.last_login = datetime.now(timezone.utc)
        try:
            db.commit()
            db.refresh(user)
        except Exception as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("UserCRUD.update_last_login failed (user_id=%s): %s", user.user_id, e)
            raise

    @staticmethod
    def mark_chat_cleared(db: Session, user_id: int) -> User | None:
        user = UserCRUD.get_by_id(db, user_id)
        if user:
            user.chat_cleared_at = datetime.now(timezone.utc)
            try:
                db.commit()
                db.refresh(user)
            except Exception as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("UserCRUD.mark_chat_cleared failed (user_id=%s): %s", user_id, e)
                raise
        return user

    @staticmethod
    def set_password_reset_token(db: Session, user: User, token: str, expire: datetime):
        user.reset_token = token
        user.reset_token_expires = expire
        try:
            db.commit()
            db.refresh(user)
        except Exception as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("UserCRUD.set_password_reset_token failed (user_id=%s): %s", user.user_id, e)
            raise
        return user

    @staticmethod
    def clear_reset_token(db: Session, user: User):
        user.reset_token         = None
        user.reset_token_expires = None
        try:
            db.commit()
        except Exception as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("UserCRUD.clear_reset_token failed (user_id=%s): %s", user.user_id, e)
            raise

    @staticmethod
    def is_reset_token_valid(user: User, token: str) -> bool:
        if user.reset_token != token:
            return False
        if not user.reset_token_expires:
            return False
        return not datetime.now(timezone.utc) > user.reset_token_expires

    @staticmethod
    def update(db: Session, user_id: int, updated_data: dict | BaseModel, actor_id) -> User | None:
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

            try:
                db.commit()
                db.refresh(user_record)
            except Exception as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("UserCRUD.update failed (user_id=%s): %s", user_id, e)
                raise
        return user_record

    @staticmethod
    def delete(db: Session, user_id: int, actor_id) -> bool:
        from .company_events import CompanyCRUD  # Lazy Import
        from .graphs_events import GraphsCRUD  # Lazy Import

        user_record = UserCRUD.get_by_id(db, user_id)
        if not user_record:
            return False

        try:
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
        except Exception as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("UserCRUD.delete failed (user_id=%s): %s", user_id, e)
            raise

    @staticmethod
    def get_by_ids(db: Session, ids: list[int]) -> list[User]:
        if not ids:
            return []
        return db.query(User).filter(User.user_id.in_(ids)).all()
