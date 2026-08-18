
from pydantic import Field

from ...config import settings
from backend.sfa_agent.contracts import SchemaSelection

from ...constants import InteractionStatus
from .base import BaseSchema


class InteractionCreate(BaseSchema):
    session_id: int


class ChatRequest(BaseSchema):
    message: str = Field(
        ...,
        min_length=1,
        max_length=settings.CHAT_MESSAGE_MAX_LENGTH,
    )
    model: str | None = None
    # Per-session user toggle (chat page checkbox). AND-ed with the super
    # admin's per-model thinking_enabled toggle in _build_model_specs.
    thinking: bool = False
    # SFAv2 schema helper: user-selected tents/tables/columns from the chat
    # drawer. When present and valid, the pipeline skips the tents/tables LLM
    # agents and narrows the loop's schema context to the selection.
    selection: SchemaSelection | None = None
    status: InteractionStatus = InteractionStatus.PENDING


class Performance(BaseSchema):
    response_time:  float
    api_call_count: int
    memory_usage:   float


class DashboardOut(BaseSchema):
    active_users: int
    companies: int
    total_cost: float
    active_databases: int
    total_interactions: int


class ModelUsageOut(BaseSchema):
    model: str
    input_cache_hit: int
    input_cache_miss: int
    output: int
    cost: float
    calls: int
    response_time_sum: float
    response_time_count: int
    memory_usage_sum: float
    memory_usage_count: int
    feedback_positive: int
    feedback_total: int
    avg_response_time: float
    avg_memory_usage: float
    feedback: float


class UsageBreakdownOut(BaseSchema):
    totals: dict
    daily: list[dict]
    by_model: list[dict]