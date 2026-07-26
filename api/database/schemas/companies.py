from pydantic import BaseModel, Field, model_validator, EmailStr
from datetime import datetime
from typing import Optional, List, Any, Dict

from ...constants import CompanyPlan, GraphType, MetricFormat, PLAN_LIMITS
from .base import BaseSchema
from ...constants import AIModel
from .tents import TentStatusSchema

class GraphConfig(BaseModel):
    graph_type: GraphType = GraphType.BAR
    title: Optional[str] = "Performance Overview"
    
    x_column: Optional[str] = None
    x_format: MetricFormat = MetricFormat.TEXT
    
    y_column: Optional[str] = None
    y_format: MetricFormat = MetricFormat.CURRENCY
    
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
    password: str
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
    admin_password: str

class CompanyUpdate(BaseSchema):
    company_name: Optional[str] = None
    plan: Optional[CompanyPlan] = None
    settings: Optional[CompanySettings] = None

class CompanyOut(CompanyBase):
    company_id: int
    databases_count: int
    managers_count: int
    total_tables_count: int = 0
    total_storage_mb: float = 0.0
    company_created_at: datetime
    logo: Optional[str] = None

    @model_validator(mode='before')
    @classmethod
    def apply_plan_limits(cls, data: Any) -> Any:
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
            else:
                settings.tent_config.total_allowed = limits['dbs']
                settings.tent_config.current_count = databases_count
                settings.manager_config.total_allowed = limits['managers']
                settings.manager_config.current_count = managers_count

        return data
    
class CompanySummaryOut(BaseModel):
    company_id: int
    company_name: str
    plan: str
    managers_count: int
    databases_count: int
    company_created_at: datetime

    class Config:
        from_attributes = True

class ModelCostConfig(BaseModel):
    input_cost_per_1m: float  
    output_cost_per_1m: float 
    context_window: int 

MODEL_PRICING: Dict[AIModel, ModelCostConfig] = {
    
    # Prompt Guard 2 86M (Safety classifier)
    AIModel.LLAMA_GUARD_86M: ModelCostConfig(
        input_cost_per_1m=0.04,
        output_cost_per_1m=0.04,
        context_window=512
    ),

    # Llama 3.1 8B (Cheap & Fast)
    AIModel.LLAMA_31_8B: ModelCostConfig(
        input_cost_per_1m=0.05,   
        output_cost_per_1m=0.08,  
        context_window=131072
    ),

    # Llama 3.3 70B (Smart & Versatile)
    AIModel.LLAMA_33_70B: ModelCostConfig(
        input_cost_per_1m=0.59,   
        output_cost_per_1m=0.79,  
        context_window=131072
    ),

    # Local LLM (Free - running on your own hardware)
    AIModel.LOCAL_LLM: ModelCostConfig(
        input_cost_per_1m=0.00,
        output_cost_per_1m=0.00,
        context_window=8192
    )
}

class ForgotPasswordRequest(BaseModel):
    email: EmailStr
    
class ResetPasswordRequest(BaseModel):
    token:        str
    new_password: str
    
class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password:     str
