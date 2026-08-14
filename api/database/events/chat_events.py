from typing import Any

import sentry_sdk
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ...constants import InteractionStatus
from ...utils import to_dict
from ..models import Interaction, User
from ..models import Session as ChatSession
from ..schemas.interactions import Performance
from .model_usage_events import ModelUsageDailyCRUD

logger = logging.getLogger("sfa.chat_events")


class InteractionCRUD:
    @staticmethod
    def create(db: Session, interaction_data: dict | BaseModel) -> Interaction: # InteractionCreate
        data = to_dict(interaction_data)
        new_interaction = Interaction(**data)
        try:
            db.add(new_interaction)
            db.commit()
            db.refresh(new_interaction)
            return new_interaction
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error creating interaction: %s", e)
            db.rollback()
            return None
        
    @staticmethod
    def get_by_id(db: Session, interaction_id: int) -> Interaction | None:
        return (db.query(Interaction)
                .filter(Interaction.interaction_id == interaction_id)
                .first())

    @staticmethod
    def get_all_count(db:Session) -> int:
        return (
            db.query(func.count(Interaction.interaction_id))
            .scalar()
        )

    @staticmethod
    def get_entire_user_history(
        db: Session, user_id: int, cleared_at=None
    ) -> list[Interaction]:
        query = (
            db.query(Interaction)
            .join(ChatSession, Interaction.session_id == ChatSession.session_id)
            .filter(ChatSession.user_id == user_id)
        )
        if cleared_at:
            query = query.filter(Interaction.created_at >= cleared_at)
        return query.order_by(Interaction.created_at.asc()).all()

    @staticmethod
    def set_feedback(
        db: Session,
        interaction_id: int,
        feedback: bool,
        company_id: int,
    ) -> Interaction | None:
        record = (
            db.query(Interaction)
            .join(ChatSession, ChatSession.session_id == Interaction.session_id)
            .join(User, User.user_id == ChatSession.user_id)
            .filter(
                Interaction.interaction_id == interaction_id,
                User.company_id == company_id,
            )
            .first()
        )
        if record:
            record.user_feedback = feedback
            db.commit()
            db.refresh(record)
            ModelUsageDailyCRUD.record_feedback(db, record, feedback)
        return record

    @staticmethod
    def complete_interaction(
        db: Session,
        interaction_id: int,
        content: dict[str, Any],
        steps: dict[str, Any],
        model_used: dict[str, Any],
        performance_data: dict[str, Any] | Performance | None = None,
    ) -> Interaction | None:

        record = InteractionCRUD.get_by_id(db, interaction_id)
        performance_data = to_dict(performance_data)
        if record:
            try:
                record.interaction_content = content
                record.agent_steps = steps
                record.model_used = model_used
                record.status = InteractionStatus.COMPLETED

                if performance_data:
                    for key, value in performance_data.items():
                        if hasattr(record, key):
                            setattr(record, key, value)

                db.commit()
                db.refresh(record)
            except SQLAlchemyError as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("Error completing interaction: %s", e)
                return None
        return record

    @staticmethod
    def mark_failed(db: Session, interaction_id: int) -> Interaction | None:
        record = InteractionCRUD.get_by_id(db, interaction_id)
        if record:
            try:
                record.status = InteractionStatus.FAILED
                db.commit()
                db.refresh(record)
            except SQLAlchemyError as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                logger.error("Error marking interaction failed: %s", e)
                return None
        return record
