from pydantic import BaseModel, Field, model_validator, EmailStr, computed_field
from datetime import datetime
from typing import Optional, List, Any, Dict
import copy

from ...constants import CompanyPlan, GraphType, MetricFormat
from ...plans import PLAN_LIMITS
from .base import BaseSchema
from .tents import TentStatusSchema

class GraphConfig(BaseModel):
    graph_type: GraphType = GraphType.BAR
    title: Optional[str] = "Performance Overview"

    # Source: the tent + table the pinned graph is materialized from.
    tent_id: Optional[int] = None
    table: Optional[str] = None

    x_column: Optional[str] = None
    x_format: MetricFormat = MetricFormat.TEXT
    # Blank the main x-axis label except every Nth point (e.g. a year only
    # once per group of 4 quarters). Applied client-side so tooltips keep the
    # real label.
    x_every_n: Optional[int] = None

    y_column: Optional[str] = None
    y_format: MetricFormat = MetricFormat.CURRENCY

    # Secondary series on a right-hand axis; comma-separated in the form.
    y2_columns: Optional[List[str]] = None
    y2_format: MetricFormat = MetricFormat.PERCENT

    # Chart-type-specific inputs for the newer chart types.
    # candlestick: x_column + ohlc_columns (open/high/low/close, in order);
    #   value_columns[0] is plotted as volume on the right axis.
    # bubble: x_column + y_column + size_column.
    # histogram: value_column is read from y_column; bins overrides the count.
    # box: label_column + value_column (y_column).
    # heatmap: x_column + value_columns (one row per value column).
    # waterfall: x_column + value_column (y_column), cumulative running total.
    ohlc_columns: Optional[List[str]] = None
    size_column: Optional[str] = None
    bins: Optional[int] = None
    label_column: Optional[str] = None
    value_columns: Optional[List[str]] = None

    # Secondary x column on a top twin axis. x2_every_n blanks out the top-axis
    # labels except every Nth point (e.g. quarters on x, a year every 4 points).
    x2_column: Optional[str] = None
    x2_format: MetricFormat = MetricFormat.TEXT
    x2_every_n: Optional[int] = None

    # Presentation toggles (bar horizontal / area+bar stacked).
    horizontal: Optional[bool] = False
    stacked: Optional[bool] = False

    data_range_mode: Optional[str] = "all"
    data_range_limit: Optional[int] = 12

class LocalLLMConfig(BaseModel):
    enabled: bool = False
    base_url: str = "http://localhost:11434"
    model_name: str = "llama3"
    api_key: Optional[str] = None
    context_window: int = 8192

class CompanyTentSettings(BaseModel):
    total_allowed: int = 1
    current_count: int = 0
    tents_inventory: List[TentStatusSchema] = []

class CompanyManagerSettings(BaseModel):
    total_allowed: int = 2
    current_count: int = 1

class CompanySettings(BaseModel):
    graph_config_1: GraphConfig = Field(default_factory=GraphConfig)
    graph_config_2: GraphConfig = Field(default_factory=GraphConfig)
    local_llm_config: LocalLLMConfig = Field(default_factory=LocalLLMConfig)
    tent_config: CompanyTentSettings = Field(default_factory=CompanyTentSettings)
    manager_config: CompanyManagerSettings = Field(default_factory=CompanyManagerSettings)
    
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
    company_name: Optional[str] = None
    settings: Optional[CompanySettings] = None

class PlanLimits(BaseModel):
    dbs: int
    managers: int
    tables: int
    storage_mb: int

class CompanyOut(CompanyBase):
    company_id: int
    databases_count: int
    managers_count: int
    total_tables_count: int = 0
    total_storage_mb: float = 0.0
    company_created_at: datetime
    logo: Optional[str] = None

    @computed_field
    @property
    def plan_limits(self) -> PlanLimits:
        """Single source of truth for the plan's quotas (also set on the ORM
        via the before-validator above, so clients read it directly from the
        payload instead of duplicating PLAN_LIMITS in the frontend)."""
        return PlanLimits(**PLAN_LIMITS.get(self.plan, PLAN_LIMITS[CompanyPlan.FREE]))

    @model_validator(mode='before')
    @classmethod
    def apply_plan_limits(cls, data: Any) -> Any:
        if isinstance(data, dict):
            data = copy.deepcopy(data)

        plan = getattr(data, 'plan', None)
        if plan is None and isinstance(data, dict):
            plan = data.get('plan')

        settings = getattr(data, 'settings', None)
        if settings is None and isinstance(data, dict):
            settings = data.get('settings')

        managers_count = getattr(data, 'managers_count', None)
        if managers_count is None and isinstance(data, dict):
            managers_count = data.get('managers_count', 0)

        databases_count = getattr(data, 'databases_count', None)
        if databases_count is None and isinstance(data, dict):
            databases_count = data.get('databases_count', 0)

        tables_count = getattr(data, 'total_tables_count', None)
        if tables_count is None and isinstance(data, dict):
            tables_count = data.get('total_tables_count', 0)

        storage_mb = getattr(data, 'total_storage_mb', None)
        if storage_mb is None and isinstance(data, dict):
            storage_mb = data.get('total_storage_mb', 0.0)

        if plan and settings:
            limits = PLAN_LIMITS.get(plan, PLAN_LIMITS[CompanyPlan.FREE])

            if isinstance(settings, dict):
                tent_config = settings.get('tent_config')
                if not isinstance(tent_config, dict):
                    tent_config = {}
                    settings['tent_config'] = tent_config
                tent_config['total_allowed'] = limits['dbs']
                tent_config['current_count'] = databases_count

                manager_config = settings.get('manager_config')
                if not isinstance(manager_config, dict):
                    manager_config = {}
                    settings['manager_config'] = manager_config
                manager_config['total_allowed'] = limits['managers']
                manager_config['current_count'] = managers_count

                llm_config = settings.get('local_llm_config')
                if isinstance(llm_config, dict) and llm_config.get('api_key'):
                    llm_config['api_key'] = '•••'
            else:
                settings.tent_config.total_allowed = limits['dbs']
                settings.tent_config.current_count = databases_count
                settings.manager_config.total_allowed = limits['managers']
                settings.manager_config.current_count = managers_count

                llm_config = getattr(settings, 'local_llm_config', None)
                if llm_config is not None and getattr(llm_config, 'api_key', None):
                    llm_config.api_key = '•••'

        return data

