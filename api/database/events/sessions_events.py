from datetime import datetime, timezone

import sentry_sdk
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ...utils import to_dict
from ..models import Session as SessionModel

logger = logging.getLogger("sfa.sessions_events")


class SessionCRUD:
    @staticmethod
    def create(db: Session, user_id: int):
        # first we make sure that there is no active session for this user
        try:
            db.query(SessionModel).filter(
                SessionModel.user_id == user_id,
                SessionModel.is_active == True
            ).update({
                SessionModel.is_active: False,
                SessionModel.session_ended_at: datetime.now(timezone.utc)
            })

            new_session = SessionModel(user_id=user_id)
            db.add(new_session)
            db.commit()
            db.refresh(new_session)
            return new_session
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("SessionCRUD.create | user_id=%s error=%s", user_id, e)

    @staticmethod
    def get_by_id(db: Session, session_id: int) -> SessionModel | None:
        return db.query(SessionModel).filter(SessionModel.session_id == session_id).first()

    @staticmethod
    def get_active_by_user(db: Session, user_id: int) -> SessionModel | None:
        return db.query(SessionModel).filter(
            SessionModel.user_id == user_id, 
            SessionModel.is_active == True
        ).first()

    @staticmethod
    def update(db: Session, session_id: int, updated_data: dict | BaseModel):
        session_record = db.query(SessionModel).filter(SessionModel.session_id == session_id).first()
        if session_record:
            try:
                data = to_dict(updated_data, for_update=True)
                for key, value in data.items():
                    if hasattr(session_record, key):
                        setattr(session_record, key, value)
                db.commit()
                db.refresh(session_record)
            except Exception as e:
                sentry_sdk.capture_exception(e)
                db.rollback()
                logger.error("SessionCRUD.update | session_id=%s error=%s", session_id, e)
        return session_record

    @staticmethod
    def end_session(db: Session, session_id: int):
        return SessionCRUD.update(db, session_id, {
            "is_active": False,
            "session_ended_at": datetime.now(timezone.utc)
        })
        
    @staticmethod
    def set_stop_signal(db: Session, session_id: int):
        session_record = db.query(SessionModel).filter(SessionModel.session_id == session_id).first()
        if session_record:
            try:
                session_record.stop_requested = True
                db.commit()
            except Exception as e:
                sentry_sdk.capture_exception(e)
                db.rollback()
                logger.error("SessionCRUD.set_stop_signal | session_id=%s error=%s", session_id, e)

    @staticmethod
    def check_and_clear_stop_signal(db: Session, session_id: int) -> bool:
        session_record = db.query(SessionModel).filter(SessionModel.session_id == session_id).first()
        if session_record and session_record.stop_requested:
            try:
                session_record.stop_requested = False
                db.commit()
                return True
            except Exception as e:
                sentry_sdk.capture_exception(e)
                db.rollback()
                logger.error("SessionCRUD.check_and_clear_stop_signal | session_id=%s error=%s", session_id, e)
        return False

    @staticmethod
    def stop_requested(db: Session, user_id: int) -> bool:
        # populate_existing() forces a fresh read even if this session already
        # cached the row in its identity map (otherwise the flag set by the
        # /stop endpoint's own session would never be observed).
        session_record = db.query(SessionModel).filter(
            SessionModel.user_id == user_id,
            SessionModel.is_active == True
        ).populate_existing().first()
        return bool(session_record and session_record.stop_requested)
