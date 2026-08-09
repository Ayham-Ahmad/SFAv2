import asyncio
import json

from backend.data_mining.mongo_safety import mongo_filter_error, mongo_pipeline_error
from .numeric import summarize_numeric

ROW_LIMIT = 100
QUERY_TIMEOUT = 60

# Aggregation results get a much larger cap than raw finds: a monthly grouping
# over ~20 years across a few symbols is a few hundred rows, and silently
# cutting it at 100 produced truncated charts. The manager enforces the same
# cap server-side and reports a `truncated` flag when more rows existed.
AGGREGATE_ROW_LIMIT = 500

_SUPPORTED_OPERATIONS = ("find", "count", "distinct", "aggregate")


async def execute_mongo(
    data_mining,
    queries: list[dict],
    query_timeout: float = QUERY_TIMEOUT,
    row_limit: int | None = None,
) -> list[dict]:
    """Run one or more MongoDB queries against the company's tents.

    MongoDB does not speak SQL, so each query uses the manager's JSON contract:
    ``{"tent_id", "collection", "operation" ("find"|"count"|"distinct"|"aggregate"),
    "filter", "limit", "key", "pipeline"}``.

    - ``find`` → raw documents (capped at ROW_LIMIT).
    - ``count`` → one row with ``total``.
    - ``distinct`` → one row per distinct value of ``key``.
    - ``aggregate`` → an aggregation pipeline (capped at AGGREGATE_ROW_LIMIT);
      only read-only stages are allowed (``$match``/``$group``/``$sort``/
      ``$project``/``$limit``/``$unwind``), so monthly-averages / time-series
      grouping work while joins and writes stay blocked.

    ``row_limit`` raises the cap for charting so a chart can be built from the
    FULL result set even though the LLM preview stays capped (mirror of the SQL
    chart re-fetch).

    Results use the same shape as execute_retrieval so the caller (ToolsManager,
    prior_tool_results, the numeric verifier) can treat them identically. When
    the manager or adapter reports more rows than the cap, ``truncated`` is set
    and ``data`` holds only the first ``limit`` rows.
    """

    async def run_one(i: int, q: dict) -> dict:
        tent_id = q.get("tent_id")
        collection = q.get("collection")
        if not collection:
            return {
                "query_index": i,
                "error": "Missing 'collection' in the Mongo query.",
                "fixes_applied": [],
            }
        operation = q.get("operation", "find")
        if operation not in _SUPPORTED_OPERATIONS:
            return {
                "query_index": i,
                "error": f"Unsupported operation '{operation}'. Use 'find', 'count', 'distinct' or 'aggregate'.",
                "fixes_applied": [],
            }
        db_filter = q.get("filter") or {}
        if not isinstance(db_filter, dict):
            return {
                "query_index": i,
                "error": "'filter' must be a JSON object.",
                "fixes_applied": [],
            }
        filter_error = mongo_filter_error(db_filter)
        if filter_error:
            return {
                "query_index": i,
                "error": f"Filter rejected: {filter_error}",
                "fixes_applied": [],
            }

        payload = {
            "collection": collection,
            "operation": operation,
            "filter": db_filter,
        }
        if operation == "find":
            cap = row_limit if row_limit else ROW_LIMIT
            payload["limit"] = max(1, min(int(q.get("limit") or cap), cap))
        elif operation == "distinct":
            key = q.get("key")
            if not isinstance(key, str) or not key or key.startswith("$"):
                return {
                    "query_index": i,
                    "error": "Operation 'distinct' requires a plain 'key' field name.",
                    "fixes_applied": [],
                }
            payload["key"] = key
        elif operation == "aggregate":
            pipeline = q.get("pipeline")
            if not isinstance(pipeline, list) or not pipeline:
                return {
                    "query_index": i,
                    "error": "Operation 'aggregate' requires a non-empty 'pipeline' list.",
                    "fixes_applied": [],
                }
            pipeline_error = mongo_pipeline_error(pipeline)
            if pipeline_error:
                return {
                    "query_index": i,
                    "error": f"Pipeline rejected: {pipeline_error}",
                    "fixes_applied": [],
                }
            payload["limit"] = row_limit if row_limit else AGGREGATE_ROW_LIMIT
            payload["pipeline"] = pipeline
        query_json = json.dumps(payload, default=str)

        try:
            df, truncated = await asyncio.wait_for(
                data_mining.execute_mongo(tent_id, query_json, row_limit=row_limit),
                timeout=query_timeout,
            )
        except asyncio.TimeoutError:
            return {
                "query_index": i,
                "error": f"Database error: query timed out after {query_timeout}s",
                "fixes_applied": [],
            }
        except Exception as e:
            return {
                "query_index": i,
                "error": f"Database error: {e}",
                "fixes_applied": [],
            }

        op_limit = (
            row_limit
            if row_limit
            else (AGGREGATE_ROW_LIMIT if operation == "aggregate" else ROW_LIMIT)
        )
        capped = df.head(op_limit)
        result = {
            "query_index": i,
            "tent_id": tent_id,
            "collection": collection,
            "operation": operation,
            "row_count": len(df),
            "truncated": truncated or len(df) > op_limit,
            "columns": list(capped.columns),
            "data": capped.to_dict(orient="records") if not capped.empty else [],
        }
        if not df.empty:
            result["summary"] = summarize_numeric(df)
        return result

    tasks = [run_one(i, q) for i, q in enumerate(queries)]
    return await asyncio.gather(*tasks)
