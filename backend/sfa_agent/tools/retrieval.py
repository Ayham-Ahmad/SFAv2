import asyncio
import pandas as pd
from ..data_mining_seam import DataMiningClient
from ..sql_safety.validator import validate_and_fix, SQLRejected

ROW_LIMIT = 20
QUERY_TIMEOUT = 60

async def execute_retrieval(
    data_mining: DataMiningClient,
    queries: list[dict],
    schema_cache: dict[int, dict] | None = None,
    allowed_tables: dict[int, list[str]] | None = None,
    query_timeout: float = QUERY_TIMEOUT,
) -> list[dict]:
    if schema_cache is None:
        schema_cache = {}
    if allowed_tables is None:
        allowed_tables = {}

    async def run_one(i: int, q: dict) -> dict:
        tent_id = q["tent_id"]
        raw_sql = q["sql"]
        dialect = _resolve_dialect(tent_id, schema_cache)
        table_allowlist = allowed_tables.get(tent_id)
        tent_schema = schema_cache.get(tent_id, {})

        if isinstance(tent_schema, dict) and tent_schema.get("db_type") == "mongodb":
            return {
                "query_index": i,
                "error": (
                    f"Tent {tent_id} is a MongoDB source; MongoDB does not speak SQL. "
                    "Use the run_mongo tool instead."
                ),
                "fixes_applied": [],
            }

        try:
            validated = validate_and_fix(
                raw_sql,
                dialect=dialect,
                schema=tent_schema,
                allowed_tables=table_allowlist,
            )
            executed = validated.executed_sql
        except SQLRejected as e:
            return {
                "query_index": i,
                "error": f"Query rejected: {e.reason}",
                "fixes_applied": [],
            }

        try:
            df: pd.DataFrame = await asyncio.wait_for(
                data_mining.execute_sql(tent_id, executed),
                timeout=query_timeout,
            )
        except asyncio.TimeoutError:
            return {
                "query_index": i,
                "error": f"Database error: query timed out after {query_timeout}s",
                "fixes_applied": validated.fixes_applied,
            }
        except Exception as e:
            return {
                "query_index": i,
                "error": f"Database error: {e}",
                "fixes_applied": validated.fixes_applied,
            }

        capped = df.head(ROW_LIMIT)
        result = {
            "query_index": i,
            "tent_id": tent_id,
            "row_count": len(df),
            "truncated": len(df) > ROW_LIMIT,
            "columns": list(capped.columns),
            "data": capped.to_dict(orient="records") if not capped.empty else [],
            "fixes_applied": validated.fixes_applied,
        }

        if not df.empty:
            result["summary"] = _summarize_numeric(df)

        return result

    tasks = [run_one(i, q) for i, q in enumerate(queries)]
    return await asyncio.gather(*tasks)


def _resolve_dialect(tent_id: int, schema_cache: dict) -> str:
    tent_schema = schema_cache.get(tent_id, {})
    if isinstance(tent_schema, dict):
        return tent_schema.get("dialect", "sqlite")
    return "sqlite"


def _summarize_numeric(df: pd.DataFrame) -> dict:
    numeric_cols = df.select_dtypes(include="number").columns.tolist()
    summary = {}
    for col in numeric_cols:
        summary[col] = {
            "min": float(df[col].min()),
            "max": float(df[col].max()),
            "mean": float(df[col].mean()),
        }
    return summary
