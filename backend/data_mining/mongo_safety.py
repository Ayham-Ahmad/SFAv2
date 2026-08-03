from typing import Any

# Operators the agent may use in a Mongo filter. Everything else that starts
# with ``$`` is rejected — including the server-side JavaScript executors
# ``$where`` / ``$function`` / ``$accumulator``, ``$expr`` and ``$regex``.
_ALLOWED_OPERATORS = {
    "$eq",
    "$ne",
    "$gt",
    "$gte",
    "$lt",
    "$lte",
    "$in",
    "$nin",
    "$and",
    "$or",
    "$nor",
    "$not",
    "$exists",
    "$type",
}

_FORBIDDEN_OPERATORS = {
    "$where",
    "$function",
    "$expr",
    "$accumulator",
    "$regex",
    "$options",
    "$mod",
    "$jsonSchema",
    "$text",
    "$geoWithin",
    "$geoIntersects",
}


def mongo_filter_error(filter_obj: Any) -> str | None:
    """Return an error string when `filter_obj` is unsafe for the server, else None.

    Walks the whole filter (dicts and lists) and rejects any ``$``-prefixed
    operator that is not explicitly allowlisted. Plain field names and their
    scalar/list values pass through untouched.
    """
    return _check(filter_obj)


def _check(node: Any) -> str | None:
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(key, str) and key.startswith("$"):
                if key in _FORBIDDEN_OPERATORS:
                    return f"Filter operator '{key}' is not allowed."
                if key not in _ALLOWED_OPERATORS:
                    return f"Unknown filter operator '{key}' is not allowed."
            error = _check(value)
            if error:
                return error
    elif isinstance(node, list):
        for item in node:
            error = _check(item)
            if error:
                return error
    return None
