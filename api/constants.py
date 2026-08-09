from enum import Enum

class UserRole(str, Enum):
    SUPERADMIN = "superadmin"
    ADMIN = "admin"
    MANAGER = "manager"

class ModelRole(str, Enum):
    TESTING = "testing"

class TableName(str, Enum):
    USERS = "users"
    COMPANIES = "companies"
    TENTS = "tents"

class ActionType(str, Enum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"

class CompanyPlan(str, Enum):
    FREE = "free"
    PRO = "pro"
    ULTRA = "ultra"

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
    SCATTER = "scatter"
    CANDLESTICK = "candlestick"
    BUBBLE = "bubble"
    HISTOGRAM = "histogram"
    BOX = "box"
    HEATMAP = "heatmap"
    WATERFALL = "waterfall"

    @classmethod
    def values_list(cls) -> list[str]:
        return [member.value for member in cls]

    @classmethod
    def normalize(cls, value: str) -> str:
        if value in cls.values_list():
            return value
        return (
            f"Unsupported chart type: {value}. Supported types: "
            + ", ".join(cls.values_list()) + "."
        )


class MetricFormat(str, Enum):
    TEXT = "text"
    CURRENCY = "currency"
    PERCENT = "percent"
    NUMBER = "number"
    COMPACT = "compact"
    DATE = "date"
    DURATION = "duration"

    @classmethod
    def values_list(cls) -> list[str]:
        return [member.value for member in cls]