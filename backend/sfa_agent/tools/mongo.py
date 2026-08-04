import asyncio
import json

from backend.data_mining.mongo_safety import mongo_filter_error
from .numeric import summarize_numeric

ROW_LIMIT = 100
QUERY_TIMEOUT = 60

_SUPPORTED_OPERATIONS = ("find", "count")


async def execute_mongo(
    data_mining,
    queries: list[dict],
    query_timeout: float = QUERY_TIMEOUT,
) -> list[dict]:
    """Run one or more MongoDB queries against the company's tents.

    MongoDB does not speak SQL, so each query uses the manager's JSON contract:
    ``{"tent_id", "collection", "operation" ("find"|"count"), "filter", "limit"}``.
    Results use the same shape as execute_retrieval so the caller (ToolsManager,
    prior_tool_results, the numeric verifier) can treat them identically.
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
                "error": f"Unsupported operation '{operation}'. Use 'find' or 'count'.",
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
            payload["limit"] = max(1, min(int(q.get("limit") or ROW_LIMIT), ROW_LIMIT))
        query_json = json.dumps(payload, default=str)

        try:
            df = await asyncio.wait_for(
                data_mining.execute_mongo(tent_id, query_json),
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

        capped = df.head(ROW_LIMIT)
        result = {
            "query_index": i,
            "tent_id": tent_id,
            "collection": collection,
            "operation": operation,
            "row_count": len(df),
            "truncated": len(df) > ROW_LIMIT,
            "columns": list(capped.columns),
            "data": capped.to_dict(orient="records") if not capped.empty else [],
        }
        if not df.empty:
            result["summary"] = summarize_numeric(df)
        return result

    tasks = [run_one(i, q) for i, q in enumerate(queries)]
    return await asyncio.gather(*tasks)
