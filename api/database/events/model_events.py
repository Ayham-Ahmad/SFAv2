import sentry_sdk
from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ...constants import ModelRole
from ...utils import to_dict
from ..models import ModelConfig
from ..schemas.model_configs import ModelConfigCreate, ModelConfigUpdate

logger = logging.getLogger("sfa.model_events")


class ModelConfigCRUD:
    
    @staticmethod
    def create(db: Session, data: ModelConfigCreate) -> ModelConfig | None:
        existing = ModelConfigCRUD.get_by_model_id(db, data.model_id)
        if existing:
            return None
        data = to_dict(data)
        record = ModelConfig(**data)
        try:
            db.add(record)
            db.commit()
            db.refresh(record)
            return record
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error creating model config: %s", e)
            db.rollback()
            return None

    @staticmethod
    def get_by_id(db: Session, config_id: int) -> ModelConfig | None:
        return db.query(ModelConfig).filter(ModelConfig.model_config_id == config_id).first()

    @staticmethod
    def get_all(db: Session) -> list[ModelConfig]:
        return db.query(ModelConfig).order_by(ModelConfig.model_config_id.asc()).all()

    @staticmethod
    def get_active_for_plan(db: Session, plan: str) -> list[ModelConfig]:
        all_active = db.query(ModelConfig).filter(ModelConfig.active == True).all()
        return [
            m for m in all_active
            if isinstance(m.plans, list) and plan in m.plans
        ]

    @staticmethod
    def get_by_model_id(db: Session, model_id: str) -> ModelConfig | None:
        return db.query(ModelConfig).filter(ModelConfig.model_id == model_id).first()

    @staticmethod
    def get_superadmin_usable(db: Session) -> list[ModelConfig]:
        return (db.query(ModelConfig)
                .filter(or_(ModelConfig.active.is_(True),ModelConfig.role == ModelRole.TESTING))
                .all()
        )

    @staticmethod
    def get_intent_model(db: Session) -> ModelConfig | None:
        return db.query(ModelConfig).filter(ModelConfig.is_intent_model == True).first()
    
    @staticmethod
    def toggle_active(db: Session, config_id: int) -> ModelConfig | None:
        record = ModelConfigCRUD.get_by_id(db, config_id)
        if not record:
            return None
        record.active = not record.active
        try:
            db.commit()
            db.refresh(record)
            return record
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error toggle active: %s", e)
            db.rollback()
            return None

    @staticmethod
    def set_intent_model(db: Session, config_id: int) -> ModelConfig | None:
        record = ModelConfigCRUD.get_by_id(db, config_id)
        if not record:
            return None

        try:
            db.query(ModelConfig).update({"is_intent_model": False})
            record.is_intent_model = True
            db.commit()
            db.refresh(record)
            return record
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None  
    
    @staticmethod
    def update(db: Session, config_id: int, data: ModelConfigUpdate) -> ModelConfig | None:
        record = ModelConfigCRUD.get_by_id(db, config_id)
        if not record:
            return None
        updates = to_dict(data, True)
        try:
            for key, value in updates.items():
                setattr(record, key, value)
            db.commit()
            db.refresh(record)
            return record
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("Error updating model config: %s", e)
            return None

    @staticmethod
    def delete(db: Session, config_id: int) -> bool:
        record = ModelConfigCRUD.get_by_id(db, config_id)
        if not record:
            return False
        try:
            db.delete(record)
            db.commit()
            return True
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error deleting model config: %s", e)
            db.rollback()
            return False
