import sentry_sdk
from sqlalchemy.orm import Session
from typing import Optional, List

from ..models import ModelConfig
from ...utils import to_dict
from ...constants import AIModel, MODEL_ROLE_TESTING
from ..schemas.model_configs import ModelConfigCreate, ModelConfigUpdate


DEFAULT_MODELS = [
    {
        "model_id": AIModel.OPENAI_GPT_OSS_120B.value,
        "display_name": "GPT-OSS 120B",
        "provider": "groq",
        "input_price": 0.15,
        "output_price": 0.60,
        "context_window": 131072,
        "plans": ["free", "pro", "ultra"],
        "active": True,
        "is_intent_model": False,
    },
    {
        "model_id": AIModel.QWEN_3_27B.value,
        "display_name": "Qwen 3.6 27B",
        "provider": "groq",
        "input_price": 0.10,
        "output_price": 0.40,
        "context_window": 65536,
        "plans": ["free", "pro", "ultra"],
        "active": True,
        "is_intent_model": False,
    },
    {
        "model_id": AIModel.GPT_OSS_20B.value,
        "display_name": "GPT-OSS 20B",
        "provider": "groq",
        "input_price": 0.05,
        "output_price": 0.15,
        "context_window": 32768,
        "plans": ["free", "pro", "ultra"],
        "active": True,
        "is_intent_model": True,
    },
    {
        "model_id": AIModel.LOCAL_LLM.value,
        "display_name": "Local LLM",
        "provider": "local",
        "input_price": 0.00,
        "output_price": 0.00,
        "context_window": 8192,
        "plans": ["ultra"],
        "active": True,
        "is_intent_model": False,
    },
]


class ModelConfigCRUD:

    @staticmethod
    def seed_defaults(db: Session):
        # Business rule (v0.8): every cloud model is available to every plan;
        # the only per-plan difference is that the Local LLM is Ultra-only.
        # Plans are synced each startup so an existing install is migrated to
        # the same rule. `active` and other fields are left untouched so a
        # super-admin can still disable a model or add custom ones.
        existing_ids = {m.model_id for m in db.query(ModelConfig.model_id).all()}
        for entry in DEFAULT_MODELS:
            if entry["model_id"] not in existing_ids:
                db.add(ModelConfig(**entry))
            else:
                record = db.query(ModelConfig).filter(ModelConfig.model_id == entry["model_id"]).first()
                if record and (record.plans or []) != entry["plans"]:
                    record.plans = entry["plans"]
        db.commit()

    @staticmethod
    def get_all(db: Session) -> List[ModelConfig]:
        return db.query(ModelConfig).order_by(ModelConfig.model_config_id.asc()).all()

    @staticmethod
    def get_active(db: Session) -> List[ModelConfig]:
        return db.query(ModelConfig).filter(ModelConfig.active == True).all()

    @staticmethod
    def get_active_for_plan(db: Session, plan: str) -> List[ModelConfig]:
        all_active = db.query(ModelConfig).filter(ModelConfig.active == True).all()
        return [
            m for m in all_active
            if isinstance(m.plans, list) and plan in m.plans
        ]

    @staticmethod
    def get_by_model_id(db: Session, model_id: str) -> Optional[ModelConfig]:
        return db.query(ModelConfig).filter(ModelConfig.model_id == model_id).first()

    @staticmethod
    def get_superadmin_usable(db: Session) -> List[ModelConfig]:
        all_rows = ModelConfigCRUD.get_all(db)
        return [
            m for m in all_rows
            if m.active or m.role == MODEL_ROLE_TESTING
        ]

    @staticmethod
    def get_by_config_id(db: Session, config_id: int) -> Optional[ModelConfig]:
        return db.query(ModelConfig).filter(ModelConfig.model_config_id == config_id).first()

    @staticmethod
    def create(db: Session, data: ModelConfigCreate) -> Optional[ModelConfig]:
        existing = ModelConfigCRUD.get_by_model_id(db, data.model_id)
        if existing:
            return None
        record = ModelConfig(**data.model_dump())
        try:
            db.add(record)
            db.commit()
            db.refresh(record)
            return record
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None

    @staticmethod
    def update(db: Session, config_id: int, data: ModelConfigUpdate) -> Optional[ModelConfig]:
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
        except Exception as e:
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
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return False

    @staticmethod
    def toggle_active(db: Session, config_id: int) -> Optional[ModelConfig]:
        record = ModelConfigCRUD.get_by_config_id(db, config_id)
        if not record:
            return None
        record.active = not record.active
        try:
            db.commit()
            db.refresh(record)
            return record
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None

    @staticmethod
    def get_model_pricing(db: Session, model_id: str) -> Optional[dict]:
        record = ModelConfigCRUD.get_by_model_id(db, model_id)
        if not record:
            return None
        return {
            "input_price": record.input_price,
            "output_price": record.output_price,
            "context_window": record.context_window,
        }

    @staticmethod
    def increment_usage(db: Session, model_id: str, tokens: int = 0, calls: int = 1):
        record = ModelConfigCRUD.get_by_model_id(db, model_id)
        if record:
            record.total_tokens_used += tokens
            record.total_api_calls += calls
            db.commit()

    MIN_INTENT_CONTEXT = 512

    @staticmethod
    def set_intent_model(db: Session, config_id: int) -> tuple:
        record = ModelConfigCRUD.get_by_config_id(db, config_id)
        if not record:
            return None, "Model not found."
        # The intent model drives intent/tent/table classification (structured
        # output) and may stay usable even when it is removed from the reasoning
        # plans and deactivated. Only the context window is enforced here.
        if record.context_window < ModelConfigCRUD.MIN_INTENT_CONTEXT:
            return None, f"Intent model requires at least {ModelConfigCRUD.MIN_INTENT_CONTEXT} context window (this model has {record.context_window})."

        db.query(ModelConfig).update({"is_intent_model": False})
        record.is_intent_model = True
        try:
            db.commit()
            db.refresh(record)
            return record, None
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None, str(e)

    @staticmethod
    def unset_intent_model(db: Session):
        db.query(ModelConfig).update({"is_intent_model": False})
        db.commit()

    @staticmethod
    def get_intent_model(db: Session) -> Optional[ModelConfig]:
        # No active filter: the selected intent model is used for intent/tent/
        # table classification even if it was removed from the reasoning plans
        # and became inactive. Without this, editing a model's plans deactivated
        # it and every chat crashed with "No intent model configured".
        return db.query(ModelConfig).filter(ModelConfig.is_intent_model == True).first()
