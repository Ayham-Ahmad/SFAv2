import json
import asyncio
import logging
import pandas as pd
from sqlalchemy.orm import Session

from api.config import settings
from api.constants import DatabaseType
from api.database.models import TentDatabase
from api.database.events.tent_events import TentCRUD
from backend.services.tenant_manager import MultiTenantDBManager
from backend.sfa_agent.llm_client import LLMClient
from backend.sfa_agent.pipeline import run_pipeline
from backend.sfa_agent.streaming import EventBus

logger = logging.getLogger("sfa.adapter")

# Tent db_type -> sqlglot dialect used for SQL validation/rewrite. CSV is
# backed by a temp SQLite engine, so it inherits the sqlite dialect. MongoDB
# does not speak SQL at all and is handled by the run_mongo tool instead.
_DB_TYPE_DIALECT = {
    DatabaseType.SQLITE: "sqlite",
    DatabaseType.CSV: "sqlite",
    DatabaseType.MYSQL: "mysql",
    DatabaseType.POSTGRESQL: "postgres",
    DatabaseType.MONGODB: "mongo",
}


def build_schema_cache(
    db: Session,
    company_id: int,
    tent_ids: list[int],
) -> dict[int, dict]:
    tents = (
        db.query(TentDatabase)
        .filter(
            TentDatabase.company_id == company_id,
            TentDatabase.db_id.in_(tent_ids),
            TentDatabase.is_active == True,
        )
        .all()
    )
    cache = {}
    for tent in tents:
        raw = tent.cached_schema or {}
        data = raw.get("data") if isinstance(raw, dict) and "data" in raw else raw
        tables = data.get("tables", {}) if isinstance(data, dict) else {}
        entry = dict(tables)
        entry["db_type"] = tent.db_type
        entry["dialect"] = _DB_TYPE_DIALECT.get(tent.db_type, "sqlite")
        cache[tent.db_id] = entry
    return cache


class AgentDataMining:
    def __init__(self, db: Session, company_id: int):
        self._db = db
        self._company_id = company_id

    def _get_owned_tent(self, tent_id: int) -> TentDatabase:
        tent = TentCRUD.get_by_id(self._db, tent_id)
        if not tent or tent.company_id != self._company_id:
            raise PermissionError(f"Tent {tent_id} not found or not owned by company.")
        return tent

    async def execute_sql(self, tent_id: int, sql: str) -> pd.DataFrame:
        tent = self._get_owned_tent(tent_id)
        if tent.db_type == DatabaseType.MONGODB:
            raise RuntimeError(
                f"Tent {tent_id} is a MongoDB source; MongoDB does not speak SQL. "
                "Use the run_mongo tool instead."
            )
        response = await MultiTenantDBManager.execute_query_for_tent(tent, sql.strip())
        if not response.get("success"):
            msg = response.get("error") or response.get("message") or "query failed"
            raise RuntimeError(msg)
        return _rows_to_dataframe(response.get("data", {}))

    async def execute_mongo(self, tent_id: int, query: str) -> pd.DataFrame:
        tent = self._get_owned_tent(tent_id)
        if tent.db_type != DatabaseType.MONGODB:
            raise RuntimeError(
                f"Tent {tent_id} is not a MongoDB source (db_type={tent.db_type}); "
                "run_mongo only works on MongoDB tents."
            )
        response = await MultiTenantDBManager.execute_query_for_tent(tent, query)
        if not response.get("success"):
            msg = response.get("error") or response.get("message") or "query failed"
            raise RuntimeError(msg)
        return _rows_to_dataframe(response.get("data", {}))

    async def get_schema(self, tent_id: int) -> dict:
        tent = TentCRUD.get_by_id(self._db, tent_id)
        if not tent:
            return {}
        raw = tent.cached_schema or {}
        data = raw.get("data") if isinstance(raw, dict) and "data" in raw else raw
        tables = data.get("tables", {}) if isinstance(data, dict) else {}
        return tables


def _rows_to_dataframe(payload: dict) -> pd.DataFrame:
    rows = payload.get("rows", [])
    columns = payload.get("columns", [])
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=columns)
    for col in df.columns:
        try:
            converted = pd.to_numeric(df[col], errors="coerce")
            if not converted.isna().all():
                df[col] = converted
        except Exception:
            pass
    numeric_cols = df.select_dtypes(include=["number"]).columns
    df[numeric_cols] = df[numeric_cols].round(2)
    return df


async def build_event_stream(
    event_bus: EventBus,
) -> str:
    q = event_bus.subscribe()
    try:
        while True:
            msg = await asyncio.wait_for(q.get(), timeout=30.0)
            event = msg["event"]
            data = msg["data"]
            if event == "done":
                yield f"event: done\ndata: {json.dumps({})}\n\n"
                return
            if event == "step":
                yield f"event: step\ndata: {json.dumps({'stage': data.get('stage', ''), 'label': data.get('label', '')})}\n\n"
            elif event == "thought":
                yield f"event: thought\ndata: {json.dumps({'iteration': data.get('iteration', 0), 'text': data.get('text', '')})}\n\n"
            elif event == "graph":
                yield f"event: graph\ndata: {json.dumps(data.get('chart_config', {}))}\n\n"
            elif event == "error":
                yield f"event: error\ndata: {json.dumps({'code': data.get('code', ''), 'message': data.get('message', ''), 'success': False})}\n\n"
                return
            elif event == "answer":
                yield f"event: answer\ndata: {json.dumps({'text': data.get('text', ''), 'verified': data.get('verified', False)})}\n\n"
            else:
                yield f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"
    except asyncio.TimeoutError:
        yield f"event: error\ndata: {json.dumps({'code': 'timeout', 'message': 'No event received for 30s'})}\n\n"
    finally:
        event_bus.unsubscribe(q)
