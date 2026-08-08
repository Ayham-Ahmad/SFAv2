import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration
from .config import settings
from backend.utils.logger import logging

from api.routes.auth        import router as auth_router
from api.routes.tents       import router as tents_router
from api.routes.users       import router as users_router
from api.routes.admin       import router as admin_router
from api.routes.super_admin import router as super_admin_router
from api.routes.notifications import router as notifications_router
from api.routes.chat        import router as chat_router
from api.routes.graphs      import router as graphs_router
from api.routes.pages       import router as pages_router
from api.routes.views       import router as views_router

from .database.database import engine, Base

logger = logging.getLogger("sfa.main")

# Lightweight idempotent migrations for SQLite (no alembic in this project).
# Each entry: table -> list of (column_name, column_sql). Columns already present
# are skipped, so this is safe to run on every startup.
_GRAPH_MIGRATIONS = {
    "generated_graphs": [
        ("tent_id", "tent_id INTEGER"),
        ("tables", "tables JSON"),
        ("columns", "columns JSON"),
        ("source_type", "source_type VARCHAR(20)"),
        ("source_query", "source_query TEXT"),
        ("source_expression", "source_expression TEXT"),
    ],
    "users": [
        ("chat_cleared_at", "chat_cleared_at DATETIME"),
    ],
    "model_configs": [
        ("role", "role VARCHAR(50) DEFAULT ''"),
        ("thinking_enabled", "thinking_enabled BOOLEAN DEFAULT 0"),
        ("input_price_cache_hit", "input_price_cache_hit FLOAT"),
    ],
    "tents": [
        ("db_status", "db_status VARCHAR(20) DEFAULT ''"),
    ],
    "system_notifications": [
        ("source", "source VARCHAR(50)"),
        ("details", "details TEXT"),
        ("entity_id", "entity_id INTEGER"),
        ("scope", "scope VARCHAR(10) DEFAULT 'all'"),
        ("recipient_id", "recipient_id INTEGER"),
        ("thread_id", "thread_id VARCHAR(50)"),
        ("read_at", "read_at DATETIME"),
    ],
    "notification_reads": [
        ("dismissed", "dismissed BOOLEAN DEFAULT 0"),
    ],
}


def _run_lightweight_migrations():
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    for table_name, cols in _GRAPH_MIGRATIONS.items():
        if table_name not in inspector.get_table_names():
            continue
        existing = {c["name"] for c in inspector.get_columns(table_name)}
        with engine.begin() as conn:
            for col_name, col_sql in cols:
                if col_name in existing:
                    continue
                try:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_sql}"))
                    logger.info("migration | added column %s.%s", table_name, col_name)
                except Exception as e:
                    logger.warning("migration | column %s.%s failed: %s", table_name, col_name, e)


def _fix_null_model_roles():
    # Existing DBs migrated before the DEFAULT '' fix stored NULL roles; the
    # ModelConfigOut schema requires a string. Coerce any NULL to '' on startup.
    from sqlalchemy import text
    from api.database.database import SessionLocal

    db = SessionLocal()
    try:
        result = db.execute(text("UPDATE model_configs SET role = '' WHERE role IS NULL"))
        if result.rowcount:
            db.commit()
            logger.info("migration | normalized %d NULL model_configs.role to ''", result.rowcount)
    except Exception as e:
        db.rollback()
        logger.warning("migration | model role normalization failed: %s", e)
    finally:
        db.close()


def _fix_legacy_interaction_content():
    # One-time data fix: older rows stored interaction_content as a plain answer
    # string (e.g. "Hello!..."). Rewrite them to the modern dict shape
    # {"answer": ..., "event_log": [...]} so consumers can always call .get().
    from sqlalchemy import inspect
    from api.database.database import SessionLocal
    from api.database.models import Interaction

    inspector = inspect(engine)
    if "interactions" not in inspector.get_table_names():
        return
    db = SessionLocal()
    try:
        rows = db.query(Interaction).filter(Interaction.interaction_content.isnot(None)).all()
        converted = 0
        for row in rows:
            content = row.interaction_content
            if isinstance(content, str):
                row.interaction_content = {"answer": content, "event_log": []}
                converted += 1
            elif isinstance(content, dict) and "answer" not in content and "message" in content:
                row.interaction_content = {"answer": content["message"], "event_log": []}
                converted += 1
        if converted:
            db.commit()
            logger.info("migration | converted %d legacy interactions to dict format", converted)
    except Exception as e:
        db.rollback()
        logger.warning("migration | legacy interaction fix failed: %s", e)
    finally:
        db.close()


# Warmup
@asynccontextmanager
async def lifespan(app: FastAPI):
    from backend.utils.encryption import validate_encryption_key
    validate_encryption_key()
    logger.info("Encryption key valid.")
    
    logger.info("Connecting to Database...")
    Base.metadata.create_all(bind=engine)
    _run_lightweight_migrations()
    _fix_null_model_roles()
    _fix_legacy_interaction_content()

    from api.database.database import SessionLocal
    from api.database.events.model_events import ModelConfigCRUD
    db = SessionLocal()
    try:
        ModelConfigCRUD.seed_defaults(db)
    finally:
        db.close()

    from backend.core.event_bus import event_bus
    app.state.event_bus = event_bus
    logger.info("Event bus attached to app.state.")

    logger.info("Warming up AI modules and Vector DB...")
    from langchain_groq import ChatGroq
    from backend.core.RAG.db_loader import load_vector_db 
    vector_db = load_vector_db()
    if vector_db:
        app.state.vector_db = vector_db
        logger.info("Vector DB attached to app.state.")

    logger.info("Warmup complete")
    yield

    logger.info("Disposing Database Engine...")
    engine.dispose()
    
    if hasattr(app.state, "vector_db"):
        del app.state.vector_db
        logger.info("Cleared Vector DB from memory.")
        
    logger.info("Shutdown complete.")

if settings.SENTRY_DSN:
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        send_default_pii=False,
        integrations=[LoggingIntegration(level=logging.ERROR, event_level=logging.ERROR)],
        traces_sample_rate=0.05,
        profiles_sample_rate=0.05,
    )

app = FastAPI(title="SFA", version="3.11", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.ALLOWED_ORIGINS.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Double-submit CSRF guard (M30): added after CORS so it runs outermost.
from .utils.csrf import enforce_csrf
app.add_middleware(BaseHTTPMiddleware, dispatch=enforce_csrf)


# Never cache /static files: a stale admin_tents.js in the browser caused
# "tent added but nothing shows / modal stuck" — the page ran old JS while the
# backend had moved to background conversion. Browsers cache ES modules hard.
async def no_cache_static(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.add_middleware(BaseHTTPMiddleware, dispatch=no_cache_static)

app.include_router(auth_router)
app.include_router(tents_router)
app.include_router(users_router)
app.include_router(admin_router)
app.include_router(super_admin_router)
app.include_router(notifications_router)
app.include_router(chat_router)
app.include_router(graphs_router)
app.include_router(pages_router)
app.include_router(views_router)

app.mount("/static", StaticFiles(directory="./frontend/static"), name="static")

if __name__ == "__main__":
    logger.info("Starting SFA Server...")
    uvicorn.run("api.main:app", host="127.0.0.1", port=8000, reload=True)