from pydantic import BaseModel
from typing import Optional
from ...constants import UserRole

class TokenData(BaseModel):
    username: Optional[str] = None
    role: Optional[UserRole] = None