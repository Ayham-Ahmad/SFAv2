import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.utils.logger import logging

logger = logging.getLogger("sfa.config")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parent.parent / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    ALGORITHM:                  str   = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int  = 1440
    DATABASE_URL:               str   = "sqlite:///./api/database/data/sfa_database.db"
    ROW_LIMIT:                  int   = 100
    CHART_ROW_LIMIT:            int   = 100000
    AGGREGATE_ROW_LIMIT:        int   = 500
    MAX_GRAPHS:                 int   = 1000
    CONNECTION_TTL_MINUTES:     int   = 30
    MAX_CACHED_CONNECTIONS:     int   = 100
    CHAT_MESSAGE_MAX_LENGTH:    int   = 2000
    MAX_CONCURRENT_TOOLS:       int   = 4
    ADMIN_PAGE_MAX_LIMIT:       int   = 100
    RESET_TOKEN_EXPIRE_MINUTES: int   = 30
    FRONTEND_URL:               str   = "http://localhost:8888"
    TENT_FILE_ROOT:             str   = "backend/data/tent_files"
    ALLOWED_ORIGINS:            str   = "http://127.0.0.1:8888,http://localhost:8888"
    SMTP_HOST:                  str   = "localhost"
    SMTP_PORT:                  int   = 1025
    SMTP_TLS:                   bool  = False
    SMTP_FROM:                  str   = "noreply@sfa.local"
    SMTP_USER:                  str   = ""
    SMTP_PASSWORD:              str   = ""
    PINNED_GRAPH_POLL_SECONDS:  int   = 5
    SECRET_KEY:                 str   = ""
    DB_ENCRYPTION_KEY:          str   = ""
    DB_ENCRYPTION_KEY_LEGACY:   str   = ""
    SENTRY_DSN:                 str   = ""
    GROQ_API_KEY:               str   = ""
    DEEPSEEK_API_KEY:           str   = ""
    DEEPSEEK_BASE_URL:          str   = ""
    SFA_PIPELINE_TIMEOUT_SECONDS: int = 600
    DEEPSEEK_TOKENIZER_PATH:    str   = ""
    NOTIFICATION_FEED_LIMIT:    int   = 50
    DEDUP_COOLDOWN_MINUTES:     int   = 30
    NOTIFICATION_CLEANUP_DAYS:  int   = 30
    PLAN_GRACE_DAYS:            int   = 5
    DEEPSEEK_MAX_OUTPUT_TOKENS: int   = 384000
    AGENT_LOOP_MAX_TOKENS:      int   = 16384
    STRUCTURED_MAX_TOKENS:      int   = 8192
    VERIFIER_MAX_TOKENS:        int   = 8192
    FORMATTER_MAX_TOKENS:       int   = 16384


settings = Settings()

if not settings.SECRET_KEY:
    raise ValueError("CRITICAL ERROR: 'SECRET_KEY' not found in .env file.")
if not settings.DB_ENCRYPTION_KEY:
    raise ValueError("CRITICAL ERROR: 'DB_ENCRYPTION_KEY' not found in .env file.")


def get_tent_root() -> str:
    return os.path.realpath(settings.TENT_FILE_ROOT)


def get_allowed_origins() -> list[str]:
    return [o.strip() for o in settings.ALLOWED_ORIGINS.split(",") if o.strip()]


def ensure_db_directory() -> None:
    if settings.DATABASE_URL.startswith("sqlite"):
        db_path = Path(settings.DATABASE_URL.replace("sqlite:///", ""))
        db_folder = db_path.parent
        if not db_folder.exists():
            db_folder.mkdir(parents=True, exist_ok=True)
            logger.info("Created directory: %s", db_folder)
