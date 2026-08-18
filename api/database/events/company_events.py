import sentry_sdk
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ...constants import ActionType, TableName, UserRole
from ...plans import company_over_limits, plan_status
from ...utils import to_dict
from ...utils.data_upload import UPLOAD_DB_TYPES
from ...utils.db_types import utcnow
from ...utils.modify_helpers import get_current_snapshot
from ...utils.settings_helpers import _merge_settings
from ..models import Company, TentDatabase, User
from .modify_events import ModificationCRUD
from .system_notification_events import SystemNotificationCRUD

logger = logging.getLogger("sfa.company_events")

class CompanyCRUD:
    @staticmethod
    def create(
        db: Session,
        company_data: dict | BaseModel,
        admin_data: dict | BaseModel,
        actor_id: int,
    ) -> Company:
        from . import UserCRUD  # Lazy import

        c_data = to_dict(company_data)
        a_data = to_dict(admin_data)

        new_company = Company(**c_data)
        db.add(new_company)
        db.flush()

        a_data["company_id"] = new_company.company_id
        a_data["role"] = UserRole.ADMIN

        try:
            actor = UserCRUD.create(db, a_data, actor_id=actor_id)

            ModificationCRUD.record_modification(
                db,
                TableName.COMPANIES,
                new_company.company_id,
                ActionType.CREATE,
                actor.user_id,
                None,
            )

            db.commit()
            db.refresh(new_company)
        except SQLAlchemyError as e:
            db.rollback()
            sentry_sdk.capture_exception(e)
            logger.error("Error creating interaction: %s", e)
            raise
        return new_company

    @staticmethod
    def get_by_id(db: Session, company_id: int) -> Company | None:
        return db.query(Company).filter(Company.company_id == company_id).first()
    
    @staticmethod
    def get_by_name(db: Session, company_name: str):
        return db.query(Company).filter(Company.company_name == company_name).first()

    @staticmethod
    def get_managers_ids(db: Session, company_id: int) -> list[int]:
        return [row[0] for row in db.query(User.user_id).filter(User.company_id == company_id).all()]

    @staticmethod
    def get_all(db: Session) -> list[Company]:
        return db.query(Company).order_by(Company.company_id).all()
    
    @staticmethod
    def get_all_count(db: Session) -> int:
        return (
            db.query(func.count(Company.company_id))
            .scalar()
        )

    @staticmethod
    def sync_plan_grace(db: Session, company):
        """just a function to check if the company exceeded the limit so it can start the grace counter"""
        before = company.plan_grace_started_at
        if company_over_limits(company):
            if company.plan_grace_started_at is None:
                company.plan_grace_started_at = utcnow()
        elif company.plan_grace_started_at is not None:
            company.plan_grace_started_at = None

        if company.plan_grace_started_at != before:
            try:
                db.commit()
                db.refresh(company)
            except SQLAlchemyError as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("Error completing interaction: %s", e)

    @staticmethod
    def plan_gate(db: Session, company: Company) -> dict:
        "just a function which run when the plan change to check the limit exceeded, get the message, and notify the user"
        CompanyCRUD.sync_plan_grace(db, company)
        status = plan_status(company)
        SystemNotificationCRUD.notify_plan_grace_warning(
            db, company, CompanyCRUD.get_managers_ids(db, company.company_id), status
        )
        return status

    @staticmethod
    def update(
        db: Session, company_id: int, updated_data: dict | BaseModel, actor_id
    ) -> Company | None:
        company_record = CompanyCRUD.get_by_id(db, company_id)
        if company_record:
            company_old_snapshot = get_current_snapshot(company_record)

            data = to_dict(updated_data, for_update=True)

            try:
                for key, value in data.items():
                    if hasattr(company_record, key):
                        if key == "settings" and isinstance(value, dict):
                            setattr(
                                company_record,
                                key,
                                _merge_settings(company_record.settings or {}, value),
                            )
                        else:
                            setattr(company_record, key, value)

                ModificationCRUD.record_modification(
                    db,
                    TableName.COMPANIES,
                    company_id,
                    ActionType.UPDATE,
                    actor_id,
                    company_old_snapshot,
                )
                db.commit()
                db.refresh(company_record)
            except SQLAlchemyError as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("Error completing interaction: %s", e)
                raise
        return company_record

    @staticmethod
    def update_company_tents_count_and_size(db: Session, tent: TentDatabase, new_schema: dict, actor_id: int) -> bool:
        old_schema = tent.cached_schema or {}
        old_tables = int(old_schema.get("total_tables", 0))
        old_size = float(old_schema.get("total_size_mb", 0.0))
        new_tables = int(new_schema.get("total_tables", 0))
        new_size = float(new_schema.get("total_size_mb", 0.0))

        company = CompanyCRUD.get_by_id(db, tent.company_id)
        if not company:
            return False
        
        company_old_snapshot = get_current_snapshot(company)

        isChanged = False
        if new_tables != old_tables:
            company.total_tables_count = new_tables
            isChanged = True
        if tent.db_type in UPLOAD_DB_TYPES and new_size != old_size:
            company.total_storage_mb = new_size
            isChanged = True

        if isChanged:
            try: 
                ModificationCRUD.record_modification(
                    db,
                    TableName.COMPANIES,
                    company.company_id,
                    ActionType.UPDATE,
                    actor_id,
                    company_old_snapshot,
                )
                db.commit()
                db.refresh(company)
            except SQLAlchemyError as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("Error completing interaction: %s", e)
                raise
            
        return True

    @staticmethod
    def _delete_all_company_managers(db: Session, company_id: int, actor_id: int):
        from .user_events import UserCRUD  # Lazy Import

        users = db.query(User).filter(User.company_id == company_id).all()
        for user in users:
            UserCRUD.delete(db, user.user_id, actor_id)

    @staticmethod
    async def _delete_all_company_tents(db: Session, company_id: int, actor_id: int):
        from .tent_events import TentCRUD  # Lazy Import

        tents = db.query(TentDatabase).filter(TentDatabase.company_id == company_id).all()
        for tent in tents:
            await TentCRUD.delete(db, tent.db_id, actor_id)

    @staticmethod
    async def delete(db: Session, company_id: int, actor_id) -> bool:
        company_record = CompanyCRUD.get_by_id(db, company_id)
        if company_record:
            try:
                CompanyCRUD._delete_all_company_managers(db, company_id, actor_id)
                await CompanyCRUD._delete_all_company_tents(db, company_id, actor_id)

                ModificationCRUD.record_modification(
                    db,
                    TableName.COMPANIES,
                    company_id,
                    ActionType.DELETE,
                    actor_id,
                    get_current_snapshot(company_record),
                )
                db.delete(company_record)
                db.commit()
                return True
            except SQLAlchemyError as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("Error completing interaction: %s", e)
                raise
        return False
