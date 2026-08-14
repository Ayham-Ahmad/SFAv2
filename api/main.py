from contextlib import asynccontextmanager

import sentry_sdk
import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sentry_sdk.integrations.logging import LoggingIntegration
from starlette.middleware.base import BaseHTTPMiddleware

from api.routes.admin import router as admin_router
from api.routes.auth import router as auth_router
from api.routes.chat import router as chat_router
from api.routes.company import router as company_router
from api.routes.graphs import router as graphs_router
from api.routes.notifications import router as notifications_router
from api.routes.pages import router as pages_router
from api.routes.super_admin import router as super_admin_router
from api.routes.tents import router as tents_router
from api.routes.users import router as users_router
from api.routes.views import router as views_router
from backend.utils.logger import logging

from .config import get_allowed_origins, settings
from .database.database import engine, init_db
from .utils.csrf import enforce_csrf

logger = logging.getLogger("sfa.main")


# Warmup
@asynccontextmanager
async def lifespan(app: FastAPI):
    from backend.utils.encryption import validate_encryption_key
    validate_encryption_key()
    logger.info("Encryption key valid.")
    
    logger.info("Connecting to Database...")
    init_db()

    from backend.core.event_bus import event_bus
    app.state.event_bus = event_bus
    logger.info("Event bus attached to app.state.")

    logger.info("Warming up AI modules and Vector DB...")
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
    
    
# Sentry Setup
if settings.SENTRY_DSN:
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        send_default_pii=False,
        integrations=[LoggingIntegration(level=logging.ERROR, event_level=logging.ERROR)],
        traces_sample_rate=0.05,
        profiles_sample_rate=0.05,
    )

app = FastAPI(title="SFA", version="0.8.2.1", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(BaseHTTPMiddleware, dispatch=enforce_csrf)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    sentry_sdk.capture_exception(exc)
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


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
app.include_router(company_router)

app.mount("/static", StaticFiles(directory="./frontend/static"), name="static")

if __name__ == "__main__":
    logger.info("Starting SFA Server...")
    uvicorn.run("api.main:app", host="127.0.0.1", port=8000, reload=True)