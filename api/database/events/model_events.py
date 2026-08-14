import sentry_sdk
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ...config import settings
from ...constants import ModelRole
from ..models import ModelConfig
from ..schemas.model_configs import ModelConfigCreate, ModelConfigUpdate

logger = logging.getLogger("sfa.model_events")


class ModelConfigCRUD:
    
    @staticmethod
    def create(db: Session, data: ModelConfigCreate) -> ModelConfig | None:
        existing = ModelConfigCRUD.get_by_model_id(db, data.model_id)
        if existing:
            return None
        record = ModelConfig(**data.model_dump())
        try:
            db.add(record)
            db.commit()
            db.refresh(record)
            return record
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None

    @staticmethod
    def update(db: Session, config_id: int, data: ModelConfigUpdate) -> ModelConfig | None:
        record = ModelConfigCRUD.get_by_config_id(db, config_id)
        if not record:
            return None
        updates = data.model_dump(exclude_unset=True)
        for key, value in updates.items():
            setattr(record, key, value)
        try:
            db.commit()
            db.refresh(record)
            return record
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None

    @staticmethod
    def delete(db: Session, config_id: int) -> bool:
        record = ModelConfigCRUD.get_by_config_id(db, config_id)
        if not record:
            return False
        try:
            db.delete(record)
            db.commit()
            return True
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return False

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
        all_rows = ModelConfigCRUD.get_all(db)
        return [
            m for m in all_rows
            if m.active or m.role == ModelRole.TESTING
        ]

    @staticmethod
    def get_by_config_id(db: Session, config_id: int) -> ModelConfig | None:
        return db.query(ModelConfig).filter(ModelConfig.model_config_id == config_id).first()

    @staticmethod
    def get_pricing(db: Session, model_id: str) -> dict:
        record = ModelConfigCRUD.get_by_model_id(db, model_id)
        if not record:
            return {
                "provider": "groq",
                "input_price": 0.0,
                "output_price": 0.0,
                "input_price_cache_hit": None,
            }
        return {
            "provider": record.provider or "groq",
            "input_price": record.input_price,
            "output_price": record.output_price,
            "input_price_cache_hit": record.input_price_cache_hit,
        }

    @staticmethod
    def toggle_active(db: Session, config_id: int) -> ModelConfig | None:
        record = ModelConfigCRUD.get_by_config_id(db, config_id)
        if not record:
            return None
        record.active = not record.active
        try:
            db.commit()
            db.refresh(record)
            return record
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None

    @staticmethod
    def set_intent_model(db: Session, config_id: int) -> tuple:
        record = ModelConfigCRUD.get_by_config_id(db, config_id)
        if not record:
            return None, "Model not found."
        if record.context_window < settings.MIN_INTENT_CONTEXT:
            return None, f"Intent model requires at least {settings.MIN_INTENT_CONTEXT} context window (this model has {record.context_window})."

        db.query(ModelConfig).update({"is_intent_model": False})
        record.is_intent_model = True
        try:
            db.commit()
            db.refresh(record)
            return record, None
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None, "Failed to update the intent model."

    @staticmethod
    def get_intent_model(db: Session) -> ModelConfig | None:
        return db.query(ModelConfig).filter(ModelConfig.is_intent_model == True).first()
