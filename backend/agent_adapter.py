import json
import asyncio
import logging
from datetime import date, datetime, time
import pandas as pd
import sentry_sdk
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
# does not speak SQL; run_sql auto-dispatches MongoDB tents to the Mongo path,
# so this dialect only ever applies to real SQL sources.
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
                "Query it through the Mongo path instead."
            )
        response = await MultiTenantDBManager.execute_query_for_tent(tent, sql.strip())
        if not response.get("success"):
            msg = response.get("error") or response.get("message") or "query failed"
            raise RuntimeError(msg)
        return _rows_to_dataframe(response.get("data", {}))

    async def execute_mongo(self, tent_id: int, query: str) -> tuple[pd.DataFrame, bool]:
        tent = self._get_owned_tent(tent_id)
        if tent.db_type != DatabaseType.MONGODB:
            raise RuntimeError(
                f"Tent {tent_id} is not a MongoDB source (db_type={tent.db_type}); "
                "the Mongo path only works on MongoDB tents."
            )
        response = await MultiTenantDBManager.execute_query_for_tent(tent, query)
        if not response.get("success"):
            msg = response.get("error") or response.get("message") or "query failed"
            raise RuntimeError(msg)
        data = response.get("data", {})
        truncated = bool(data.get("truncated")) if isinstance(data, dict) else False
        return _rows_to_dataframe(data), truncated

    async def get_schema(self, tent_id: int) -> dict:
        # Ownership is enforced here too (not just execute_sql/execute_mongo):
        # get_schema is part of the DataMiningClient seam, so a hallucinated
        # cross-company tent_id must never be able to read another company's
        # schema through any path.
        tent = self._get_owned_tent(tent_id)
        raw = tent.cached_schema or {}
        data = raw.get("data") if isinstance(raw, dict) and "data" in raw else raw
        tables = data.get("tables", {}) if isinstance(data, dict) else {}
        return tables


_IDENTIFIER_NAME_HINTS = ("id", "code", "key", "ref", "sku", "uid", "no")


def _looks_like_identifier_column(name: str) -> bool:
    lowered = name.strip().lower().replace(" ", "_")
    tokens = [t for t in lowered.split("_") if t]
    return bool(tokens) and tokens[-1] in _IDENTIFIER_NAME_HINTS


def _has_leading_zero(values) -> bool:
    for v in values:
        if v is None:
            continue
        s = str(v).strip()
        if len(s) > 1 and s.startswith("0") and not s.startswith("0."):
            return True
    return False


def _contains_datetime(values) -> bool:
    """True when a column holds date/time values.

    pandas' pd.to_numeric coerces datetime/Timestamp cells into epoch
    microseconds (1980-12-08 -> 345081600000000), which corrupted chart x-axis
    labels. Date/time columns must never be numeric-coerced — they stay as
    readable date labels.
    """
    for v in values:
        if isinstance(v, (datetime, date, pd.Timestamp)):
            return True
    return False


def _flatten_dict_cells(df: pd.DataFrame) -> pd.DataFrame:
    """Expand object columns whose values are all dicts of scalars into one flat
    column per key.

    MongoDB aggregation groups by a compound ``_id`` (e.g. ``{"year", "month",
    "symbol"}``), which pandas keeps as a dict column. Flattening turns it into
    ``year`` / ``month`` / ``symbol`` scalar columns so the model can chart clean
    labels and the numeric verifier can work on real values. SQL results never
    contain dicts, so this is a no-op for them.
    """
    for col in list(df.columns):
        non_null = [v for v in df[col] if v is not None]
        if not non_null or not all(isinstance(v, dict) for v in non_null):
            continue
        keys = [
            k
            for v in non_null
            for k, val in v.items()
            if not isinstance(val, (dict, list))
        ]
        if not keys:
            continue
        for key in dict.fromkeys(keys):
            if key in df.columns:
                continue
            df[key] = df[col].apply(
                lambda cell, k=key: cell.get(k) if isinstance(cell, dict) else None
            )
        df = df.drop(columns=[col])
    return df


def _rows_to_dataframe(payload: dict) -> pd.DataFrame:
    rows = payload.get("rows", [])
    columns = payload.get("columns", [])
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=columns)
    df = _flatten_dict_cells(df)
    for col in df.columns:
        non_null = df[col].dropna()
        if non_null.empty:
            continue
        if _looks_like_identifier_column(col):
            continue
        if _has_leading_zero(non_null):
            continue
        if _contains_datetime(non_null):
            continue
        try:
            converted = pd.to_numeric(non_null, errors="coerce")
            numeric_ratio = converted.notna().mean()
            if numeric_ratio >= 0.9 and not converted.isna().all():
                df[col] = pd.to_numeric(df[col], errors="coerce")
        except Exception as e:
            sentry_sdk.capture_exception(e)
            pass
    numeric_cols = df.select_dtypes(include=["number"]).columns
    df[numeric_cols] = df[numeric_cols].round(6)
    for col in df.select_dtypes(include=["datetime64"]).columns:
        ts = df[col].dt
        fmt = "%Y-%m-%d %H:%M:%S" if (ts.time != time(0, 0)).any() else "%Y-%m-%d"
        df[col] = ts.strftime(fmt)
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
            elif event == "graph":
                yield f"event: graph\ndata: {json.dumps(data.get('chart_config', {}))}\n\n"
            elif event == "error":
                yield f"event: error\ndata: {json.dumps({'code': data.get('code', ''), 'message': data.get('message', ''), 'success': False})}\n\n"
                return
            elif event == "answer":
                yield f"event: answer\ndata: {json.dumps({'text': data.get('text', ''), 'verified': data.get('verified', False), 'degraded': data.get('degraded', False)})}\n\n"
            else:
                yield f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"
    except asyncio.TimeoutError:
        yield f"event: error\ndata: {json.dumps({'code': 'timeout', 'message': 'No event received for 30s'})}\n\n"
    finally:
        event_bus.unsubscribe(q)
