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

# Notification routing (feature: contact + messaging + announcements).
# "all"         → every user's bell + super-admin dashboard (system events, announcements)
# "superadmin"  → super-admin dashboard only, private (contact messages)
# "user"        → a single recipient's bell (replies / read receipts)
class NotificationScope(str, Enum):
    ALL = "all"
    SUPERADMIN = "superadmin"
    USER = "user"

class NotificationLevel(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"

class NotificationSource(str, Enum):
    CONTACT = "contact"
    READ_RECEIPT = "read_receipt"
    REPLY = "reply"
    ANNOUNCEMENT = "announcement"
    PLAN = "plan"

class NotificationMessage(str, Enum):
    READ_RECEIPT = "Your message has been read by the team."

class TentStatus(str, Enum):
    IDLE = ""
    CONVERTING = "converting"
    READY = "ready"
    ERROR = "error"

class CompanyPlan(str, Enum):
    FREE = "free"
    PRO = "pro"
    ULTRA = "ultra"

class DatabaseType(str, Enum):
    SQLITE = "sqlite"
    POSTGRESQL = "postgresql"
    MYSQL = "mysql"
    CSV = "csv"
    EXCEL = "excel"
    MONGODB = "mongodb"

# Accepted file extensions per file-backed database type.
DATA_EXTENSIONS = {
    DatabaseType.SQLITE: (".db", ".sqlite", ".sqlite3"),
    DatabaseType.CSV: (".csv", ".txt"),
    DatabaseType.EXCEL: (".xlsx", ".xls", ".xlsm"),
}

UPLOAD_DB_TYPES = (DatabaseType.SQLITE, DatabaseType.CSV, DatabaseType.EXCEL)

class InteractionStatus(str, Enum):
    PENDING = "pending"
    COMPLETED = "completed"
    FAILED = "failed"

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

class MetricFormat(str, Enum):
    TEXT = "text"
    CURRENCY = "currency"
    PERCENT = "percent"
    NUMBER = "number"
    COMPACT = "compact"
    DATE = "date"
    DURATION = "duration"


GraphType.AXES_TYPES = frozenset({"bar", "line", "area", "scatter","candlestick", "bubble", "histogram", "box", "heatmap", "waterfall",})
GraphType.PIE_LIKE = frozenset({"pie", "doughnut"})
GraphType.X2_SUPPORT = frozenset({"bar", "line", "area"})
GraphType.COMPARISON = frozenset({"line", "bar", "area"})
GraphType.OHLC_TYPES = frozenset({"candlestick"})
GraphType.SIZE_TYPES = frozenset({"bubble"})
GraphType.BINNED_TYPES = frozenset({"histogram"})
GraphType.GROUPED_TYPES = frozenset({"box"})
GraphType.MATRIX_TYPES = frozenset({"heatmap"})
GraphType.FLOATING_TYPES = frozenset({"waterfall"})