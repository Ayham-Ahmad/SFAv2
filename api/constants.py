from enum import Enum

class UserRole(str, Enum):
    SUPERADMIN = "superadmin"
    ADMIN = "admin"
    MANAGER = "manager"

MODEL_ROLE_TESTING = "testing"

class TableName(str, Enum):
    USERS = "users"
    COMPANIES = "companies"
    TENTS = "tents"

class ActionType(str, Enum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"

class AIModel(str, Enum):
    OPENAI_GPT_OSS_120B = r"openai/gpt-oss-120b"
    QWEN_3_27B = r"qwen/qwen3.6-27b"
    GPT_OSS_20B = r"openai/gpt-oss-20b"
    LOCAL_LLM = "local-llm"
    # Deprecated — kept for backwards compat with existing DB rows
    LLAMA_33_70B = r"llama-3.3-70b-versatile"
    LLAMA_31_8B = r"llama-3.1-8b-instant"

class CompanyPlan(str, Enum):
    FREE = "free"
    PRO = "pro"
    ULTRA = "ultra"

PLAN_LIMITS = {
    CompanyPlan.FREE: {
        "dbs": 1,
        "managers": 2,
        "tables": 20,
        "storage_mb": 50,
        "allowed_models": [AIModel.GPT_OSS_20B, AIModel.QWEN_3_27B, AIModel.OPENAI_GPT_OSS_120B],
    },
    CompanyPlan.PRO: {
        "dbs": 5,
        "managers": 10,
        "tables": 100,
        "storage_mb": 500,
        "allowed_models": [AIModel.GPT_OSS_20B, AIModel.QWEN_3_27B, AIModel.OPENAI_GPT_OSS_120B],
    },
    CompanyPlan.ULTRA: {
        "dbs": 20,
        "managers": 50,
        "tables": 1000,
        "storage_mb": 5000,
        "allowed_models": [AIModel.GPT_OSS_20B, AIModel.QWEN_3_27B, AIModel.OPENAI_GPT_OSS_120B, AIModel.LOCAL_LLM],
    },
}

class DatabaseType(str, Enum):
    SQLITE = "sqlite"
    POSTGRESQL = "postgresql"
    MYSQL = "mysql"
    CSV = "csv"
    MONGODB = "mongodb"

class InteractionStatus(str, Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"

class LlmUsageOut(str, Enum):
    COST = "cost"
    TOKENS = "tokens"
    CALLS = "calls"
    FEEDBACK = "feedback"
    ART = "avg_response_time"
    AMU = "avg_memory_usage"
    PROVIDER = "provider"

class ThemesTypes(str, Enum):
    DARK = "dark"
    LIGHT = "light"
    AUTO = "auto"

class Languages(str, Enum):
    ENGLISH = "en"

class GraphType(str, Enum):
    BAR = "bar"
    LINE = "line"
    PIE = "pie"
    AREA = "area"
    DOUGHNUT = "doughnut"
    RADAR = "radar"
    SCATTER = "scatter"
    POLARAREA = "polararea"

class MetricFormat(str, Enum):
    TEXT = "text"
    CURRENCY = "currency"
    PERCENT = "percent"
    NUMBER = "number"
    COMPACT = "compact"
    DATE = "date"

FORBIDDEN_KEYWORDS = [
    "DROP", "DELETE", "INSERT", "UPDATE", "ALTER", "TRUNCATE", 
    "GRANT", "REVOKE", "CREATE", "REPLACE", "EXEC", "MERGE"
]