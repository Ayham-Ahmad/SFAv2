from datetime import datetime
from typing import Any

from pydantic import BaseModel

from ...constants import DatabaseType, TentStatus
from .base import BaseSchema


class TentOut(BaseSchema):
    db_id: int
    db_name: str
    db_type: DatabaseType
    is_active: bool
    is_connected: bool = False
    cached_schema: dict[str, Any] | None = None
    last_synced: datetime | None = None
    last_ping: datetime | None = None
    db_created_at: datetime
    db_status: str = TentStatus.IDLE

class TentCreate(BaseModel):
    db_name: str
    db_type: DatabaseType
    connection_config: dict[str, Any]
    is_active: bool = True
    company_id: int | None = None 

class TentUpdate(BaseModel):
    db_name: str | None = None
    connection_config: dict[str, Any] | None = None
    is_active: bool | None = None

class TentStatusSchema(BaseModel):
    db_id: int
    db_name: str
    db_type: DatabaseType
    is_connected: bool = False
    last_ping: datetime | None = None