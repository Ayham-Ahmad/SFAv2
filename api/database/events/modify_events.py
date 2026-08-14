from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ...constants import ActionType, TableName
from ...utils.modify_helpers import _get_id_column_name, get_current_snapshot
from ..models import Company, Modification, TentDatabase, User

logger = logging.getLogger("sfa.modify_events")


class ModificationCRUD:

    @staticmethod
    def _get_entity(db: Session, entity_id: int, target: str): # ✅
        """
            this function is used to get an entity by id
            it returns an obj type of user, company, or tent models
        """

        model = {TableName.USERS: User, TableName.COMPANIES: Company, TableName.TENTS: TentDatabase}.get(target)

        if not model:
            logger.warning("Model name not found: %s", target)
            return None

        id_attr = getattr(model, _get_id_column_name(target))
        return db.query(model).filter(id_attr == entity_id).first()

    @staticmethod
    def record_modification(db: Session, target_table: str, entity_id: int, action_type: str, actor_id: int | None = None, old_snapshot=None): # ✅
        """
            to use this function:
            1- use get_current_snapshot() to get the snapshot before the action
            2- make the action
            3- then just pass the old snapshot as old_snapshot
            4- commit
        """

        new_snapshot = None

        entity = ModificationCRUD._get_entity(db, entity_id, target_table)

        if entity:
            modify_key = entity.modify_key

            if action_type in [ActionType.CREATE, ActionType.UPDATE]:
                new_snapshot = get_current_snapshot(entity)

            db.query(Modification).filter(
                Modification.modify_key == modify_key,
                Modification.is_last_modified == True
            ).update({Modification.is_last_modified.key: False}, synchronize_session=False)

            new_modify = Modification(
                modify_key=modify_key,
                actor_id=actor_id,
                table_name=target_table,
                action_type=action_type,
                previous_value=old_snapshot,
                snapshot=new_snapshot,
                is_last_modified=True
            )

            db.add(new_modify)
