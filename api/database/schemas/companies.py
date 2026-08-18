import copy
import hashlib
from datetime import datetime
from typing import Any

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    computed_field,
    field_serializer,
    model_validator,
)

from ...constants import CompanyPlan, GraphType, MetricFormat
from ...plans import get_plan_limits
from .base import BaseSchema
from .tents import TentStatusSchema


class GraphConfig(BaseModel):
    graph_type: GraphType = GraphType.BAR
    title: str | None = "Performance Overview"

    # Source: the tent + table the pinned graph is materialized from.
    tent_id: int | None = None
    table: str | None = None

    x_column: str | None = None
    x_format: MetricFormat = MetricFormat.TEXT
    # Blank the main x-axis label except every Nth point (e.g. a year only
    # once per group of 4 quarters). Applied client-side so tooltips keep the
    # real label.
    x_every_n: int | None = None

    y_column: str | None = None
    y_format: MetricFormat = MetricFormat.CURRENCY

    # Secondary series on a right-hand axis; comma-separated in the form.
    y2_columns: list[str] | None = None
    y2_format: MetricFormat = MetricFormat.PERCENT

    # Chart-type-specific inputs for the newer chart types.
    # candlestick: x_column + ohlc_columns (open/high/low/close, in order);
    #   value_columns[0] is plotted as volume on the right axis.
    # bubble: x_column + y_column + size_column.
    # histogram: value_column is read from y_column; bins overrides the count.
    # box: label_column + value_column (y_column).
    # heatmap: x_column + value_columns (one row per value column).
    # waterfall: x_column + value_column (y_column), cumulative running total.
    ohlc_columns: list[str] | None = None
    size_column: str | None = None
    bins: int | None = None
    label_column: str | None = None
    value_columns: list[str] | None = None

    # Secondary x column on a top twin axis. x2_every_n blanks out the top-axis
    # labels except every Nth point (e.g. quarters on x, a year every 4 points).
    x2_column: str | None = None
    x2_format: MetricFormat = MetricFormat.TEXT
    x2_every_n: int | None = None

    # Presentation toggles (bar horizontal / area+bar stacked).
    horizontal: bool | None = False
    stacked: bool | None = False

    data_range_mode: str | None = "all"
    data_range_limit: int | None = 12

    # Live refresh interval override for this pinned graph (seconds). Blank/null
    # falls back to the company-wide live_poll_seconds default. Generated (agent)
    # graphs keep their own per-graph override in the same key of their
    # graph_config JSON, editable from the LIVE control on each card.
    live_poll_seconds: int | None = Field(default=None, ge=1, le=3600)

class LocalLLMConfig(BaseModel):
    enabled: bool = False
    base_url: str = "http://localhost:11434"
    model_name: str = "llama3"
    api_key: str | None = None
    context_window: int = 8192

class CompanyTentSettings(BaseModel):
    total_allowed: int = 1
    current_count: int = 0
    tents_inventory: list[TentStatusSchema] = []

class CompanyManagerSettings(BaseModel):
    total_allowed: int = 2
    current_count: int = 1

class CompanySettings(BaseModel):
    graph_config_1: GraphConfig = Field(default_factory=GraphConfig)
    graph_config_2: GraphConfig = Field(default_factory=GraphConfig)
    local_llm_config: LocalLLMConfig = Field(default_factory=LocalLLMConfig)
    tent_config: CompanyTentSettings = Field(default_factory=CompanyTentSettings)
    manager_config: CompanyManagerSettings = Field(default_factory=CompanyManagerSettings)

    # Company-wide live refresh interval (seconds) for graphs. Used as the
    # fallback for both pinned graphs (dashboard SSE stream) and generated
    # graphs that have no per-graph override.
    live_poll_seconds: int | None = Field(default=None, ge=1, le=3600)

class CompanyBase(BaseSchema):
    company_name: str
    plan: CompanyPlan
    settings: CompanySettings = Field(default_factory=CompanySettings)
    
class RegisterRequest(BaseSchema):
    username: str
    email: EmailStr
    password: str = Field(min_length=8)
    company_name: str
    
class RegisterResponse(BaseModel):
    success: bool
    
class CompanyCreate(BaseSchema):
    company_name: str
    
class OnboardRequest(BaseModel):
    company_name:   str
    plan:           str = "free"
    admin_username: str
    admin_email:    EmailStr
    admin_password: str = Field(min_length=8)

class CompanyUpdate(BaseSchema):
    company_name: str | None = None
    settings: CompanySettings | None = None

class PlanLimits(BaseModel):
    dbs: int
    managers: int
    tables: int
    storage_mb: int

class CompanyPlanUpdate(BaseModel):
    plan: CompanyPlan

class CompanyOut(CompanyBase):
    company_id: int
    databases_count: int
    managers_count: int
    total_tables_count: int = 0
    total_storage_mb: float = 0.0
    company_created_at: datetime
    logo: bytes | None = None

    @field_serializer("logo")
    def _logo_url(self, value: bytes | None) -> str | None:
        if not value:
            return None
        version = hashlib.sha1(value).hexdigest()[:8]
        return f"/api/company/logo?v={version}"

    @computed_field
    @property
    def plan_limits(self) -> PlanLimits:
        """Single source of truth for the plan's quotas, so clients read it
        directly from the payload instead of duplicating PLAN_LIMITS in the
        frontend."""
        return PlanLimits(**get_plan_limits(self.plan))

    @model_validator(mode='before')
    @classmethod
    def mask_local_llm_key(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = copy.deepcopy(data)

        settings = getattr(data, 'settings', None)
        if settings is None and isinstance(data, dict):
            settings = data.get('settings')

        if settings:
            if isinstance(settings, dict):
                llm_config = settings.get('local_llm_config')
                if isinstance(llm_config, dict) and llm_config.get('api_key'):
                    llm_config['api_key'] = '•••'
            else:
                llm_config = getattr(settings, 'local_llm_config', None)
                if llm_config is not None and getattr(llm_config, 'api_key', None):
                    llm_config.api_key = '•••'

        return data

