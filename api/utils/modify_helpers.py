from datetime import datetime

from ..constants import TableName
from ..database.database import Base
from ..database.models import Company, TentDatabase, User

_SENSITIVE_COLUMNS = {"reset_token", "connection_config", "avatar", "logo"}
_BLOB_LABEL_COLUMNS = {"avatar", "logo"}

def _get_id_column_name(target: str): # ✅
    if target == TableName.USERS:
        return User.user_id.key
    elif target == TableName.COMPANIES:
        return Company.company_id.key
    elif target == TableName.TENTS:
        return TentDatabase.db_id.key


def get_current_snapshot(entity: Base, exclude_modify_key: bool = True): # ✅
    """
        this function is just to return a snapshot for a row for a current entity status
    """
    if not entity:
        return None

    snapshot = {}
    for c in entity.__table__.columns:
        if exclude_modify_key and c.name == 'modify_key':
            continue
        if c.name in _SENSITIVE_COLUMNS:
            snapshot[c.name] = "[UPDATED]" if c.name in _BLOB_LABEL_COLUMNS else "[REDACTED]"
            continue

        value = getattr(entity, c.name)
        if isinstance(value, datetime):
            snapshot[c.name] = value.isoformat()
        else:
            snapshot[c.name] = value

    return snapshot
