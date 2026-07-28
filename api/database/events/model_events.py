import sentry_sdk
from sqlalchemy.orm import Session
from typing import Optional, List

from ..models import ModelConfig
from ...utils import to_dict
from ...constants import AIModel
from ..schemas.model_configs import ModelConfigCreate, ModelConfigUpdate


DEFAULT_MODELS = [
    {
        "model_id": AIModel.LLAMA_31_8B.value,
        "display_name": "Llama 3.1 8B (Instant)",
        "provider": "groq",
        "input_price": 0.05,
        "output_price": 0.08,
        "context_window": 131072,
        "plans": ["free", "pro", "ultra"],
        "active": True,
        "is_guard_model": False,
        "is_intent_model": True,
    },
    {
        "model_id": AIModel.LLAMA_33_70B.value,
        "display_name": "Llama 3.3 70B (Versatile)",
        "provider": "groq",
        "input_price": 0.59,
        "output_price": 0.79,
        "context_window": 131072,
        "plans": ["pro", "ultra"],
        "active": True,
        "is_guard_model": False,
        "is_intent_model": False,
    },
    {
        "model_id": AIModel.OPENAI_GPT_OSS_120B.value,
        "display_name": "GPT-OSS 120B",
        "provider": "groq",
        "input_price": 0.15,
        "output_price": 0.60,
        "context_window": 131072,
        "plans": ["pro", "ultra"],
        "active": True,
        "is_guard_model": False,
        "is_intent_model": False,
    },
    {
        "model_id": AIModel.LLAMA_GUARD_86M.value,
        "display_name": "Llama Prompt Guard 2 86M",
        "provider": "groq",
        "input_price": 0.04,
        "output_price": 0.04,
        "context_window": 512,
        "plans": [],
        "active": True,
        "is_guard_model": True,
        "is_intent_model": False,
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
        "is_guard_model": False,
        "is_intent_model": False,
    },
]


class ModelConfigCRUD:

    @staticmethod
    def seed_defaults(db: Session):
        existing_ids = {m.model_id for m in db.query(ModelConfig.model_id).all()}
        for entry in DEFAULT_MODELS:
            if entry["model_id"] not in existing_ids:
                db.add(ModelConfig(**entry))
            else:
                record = db.query(ModelConfig).filter(ModelConfig.model_id == entry["model_id"]).first()
                if record and (not record.plans or record.plans == []):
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

    MIN_GUARD_CONTEXT = 512
    MIN_INTENT_CONTEXT = 512

    @staticmethod
    def set_guard_model(db: Session, config_id: int) -> tuple:
        record = ModelConfigCRUD.get_by_config_id(db, config_id)
        if not record:
            return None, "Model not found."
        if not record.active:
            return None, "Cannot assign an inactive model as guard model."
        if record.context_window < ModelConfigCRUD.MIN_GUARD_CONTEXT:
            return None, f"Guard model requires at least {ModelConfigCRUD.MIN_GUARD_CONTEXT} context window (this model has {record.context_window})."

        db.query(ModelConfig).update({"is_guard_model": False})
        if record.is_intent_model:
            record.is_intent_model = False
        record.is_guard_model = True
        try:
            db.commit()
            db.refresh(record)
            return record, None
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            return None, str(e)

    @staticmethod
    def set_intent_model(db: Session, config_id: int) -> tuple:
        record = ModelConfigCRUD.get_by_config_id(db, config_id)
        if not record:
            return None, "Model not found."
        if not record.active:
            return None, "Cannot assign an inactive model as intent model."
        if record.context_window < ModelConfigCRUD.MIN_INTENT_CONTEXT:
            return None, f"Intent model requires at least {ModelConfigCRUD.MIN_INTENT_CONTEXT} context window (this model has {record.context_window})."

        db.query(ModelConfig).update({"is_intent_model": False})
        if record.is_guard_model:
            record.is_guard_model = False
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
    def unset_guard_model(db: Session):
        db.query(ModelConfig).update({"is_guard_model": False})
        db.commit()

    @staticmethod
    def unset_intent_model(db: Session):
        db.query(ModelConfig).update({"is_intent_model": False})
        db.commit()

    @staticmethod
    def get_guard_model(db: Session) -> Optional[ModelConfig]:
        return db.query(ModelConfig).filter(ModelConfig.is_guard_model == True, ModelConfig.active == True).first()

    @staticmethod
    def get_intent_model(db: Session) -> Optional[ModelConfig]:
        return db.query(ModelConfig).filter(ModelConfig.is_intent_model == True, ModelConfig.active == True).first()
