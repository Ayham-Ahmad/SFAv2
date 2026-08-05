from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field

from .base import BaseSchema

MAX_CONTEXT_WINDOW = 1_000_000_000
MAX_INPUT_PRICE = 1000.0
MAX_OUTPUT_PRICE = 1000.0


class ModelConfigCreate(BaseSchema):
    model_id: str = Field(..., min_length=1, max_length=200)
    display_name: str = Field(..., min_length=1, max_length=200)
    provider: str = Field(default="groq", max_length=50)
    input_price: float = Field(default=0.0, ge=0, le=MAX_INPUT_PRICE)
    output_price: float = Field(default=0.0, ge=0, le=MAX_OUTPUT_PRICE)
    input_price_cache_hit: Optional[float] = Field(default=None, ge=0, le=MAX_INPUT_PRICE)
    context_window: int = Field(default=0, ge=0, le=MAX_CONTEXT_WINDOW)
    plans: list = Field(default_factory=lambda: ["free", "pro", "ultra"])
    active: bool = True
    role: str = ""
    thinking_enabled: bool = False


class ModelConfigUpdate(BaseSchema):
    display_name: Optional[str] = Field(None, min_length=1, max_length=200)
    provider: Optional[str] = Field(None, max_length=50)
    input_price: Optional[float] = Field(None, ge=0, le=MAX_INPUT_PRICE)
    output_price: Optional[float] = Field(None, ge=0, le=MAX_OUTPUT_PRICE)
    input_price_cache_hit: Optional[float] = Field(None, ge=0, le=MAX_INPUT_PRICE)
    context_window: Optional[int] = Field(None, ge=0, le=MAX_CONTEXT_WINDOW)
    plans: Optional[list] = None
    active: Optional[bool] = None
    role: Optional[str] = None
    thinking_enabled: Optional[bool] = None


class ModelConfigOut(BaseSchema):
    model_config_id: int
    model_id: str
    display_name: str
    provider: str
    input_price: float
    output_price: float
    input_price_cache_hit: Optional[float] = None
    context_window: int
    plans: list
    active: bool
    role: str
    is_intent_model: bool
    thinking_enabled: bool
    added_at: datetime
    total_tokens_used: int
    total_api_calls: int
    rating: float
