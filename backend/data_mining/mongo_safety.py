import re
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

# Aggregation pipeline stages the agent may use. Everything else — including
# ``$lookup`` / ``$facet`` / ``$merge`` / ``$out`` / ``$addFields`` / ``$set`` —
# is rejected so a pipeline can only filter, group, sort, project, unwind and
# limit. No joins, no writes, no unbounded stages.
_ALLOWED_STAGES = {
    "$match",
    "$group",
    "$sort",
    "$project",
    "$limit",
    "$unwind",
}

# Expression operators the agent may use inside a pipeline. Only read-only
# arithmetic/date/string helpers; server-side JS (``$function``,
# ``$accumulator``, ``$where``) stays blocked.
_ALLOWED_EXPR_OPS = {
    "$sum",
    "$avg",
    "$min",
    "$max",
    "$count",
    "$first",
    "$last",
    "$multiply",
    "$divide",
    "$add",
    "$subtract",
    "$mod",
    "$toDouble",
    "$toInt",
    "$toDate",
    "$toString",
    "$year",
    "$month",
    "$dayOfMonth",
    "$dayOfWeek",
    "$dayOfYear",
    "$quarter",
    "$week",
    "$hour",
    "$concat",
    "$substr",
    "$substrBytes",
    "$substrCP",
}

_FIELD_PATH_RE = re.compile(r"^\$[A-Za-z_][A-Za-z0-9_.]*$")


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


def mongo_pipeline_error(pipeline: Any) -> str | None:
    """Return an error string when `pipeline` is unsafe for the server, else None.

    Validates an aggregation pipeline the same way filters are validated:
    only whitelisted stages, and inside each stage only whitelisted expression
    operators or plain ``$field`` paths. ``$lookup``/``$merge``/``$out`` and the
    server-side JS executors are rejected.
    """
    if not isinstance(pipeline, list):
        return "pipeline must be a list of stage objects."
    if not pipeline:
        return "pipeline must not be empty."
    for stage in pipeline:
        if not isinstance(stage, dict) or len(stage) != 1:
            return "each pipeline stage must be a single-key object, e.g. {\"$group\": {...}}."
        op, spec = next(iter(stage.items()))
        if not isinstance(op, str) or op not in _ALLOWED_STAGES:
            return f"Pipeline stage '{op}' is not allowed. Allowed: {', '.join(sorted(_ALLOWED_STAGES))}."
        error = _check_stage(op, spec)
        if error:
            return error
    return None


def _check_stage(op: str, spec: Any) -> str | None:
    if op == "$match":
        if not isinstance(spec, dict):
            return "$match must be a filter object."
        return mongo_filter_error(spec)
    if op == "$sort":
        if not isinstance(spec, dict) or not spec:
            return "$sort must be a non-empty object of {field: 1|-1}."
        for field, direction in spec.items():
            if field.startswith("$"):
                return f"$sort field '{field}' must be a plain field name."
            if direction not in (1, -1):
                return f"$sort direction for '{field}' must be 1 (asc) or -1 (desc)."
        return None
    if op == "$limit":
        if not isinstance(spec, int) or isinstance(spec, bool) or spec <= 0:
            return "$limit must be a positive integer."
        return None
    if op == "$group":
        if not isinstance(spec, dict):
            return "$group must be an object."
        if "_id" not in spec:
            return "$group requires an '_id' field to group by."
        for field, expr in spec.items():
            if field.startswith("$"):
                return f"$group output field '{field}' must be a plain field name."
            error = _check_expression(expr)
            if error:
                return error
        return None
    if op == "$project":
        if not isinstance(spec, dict) or not spec:
            return "$project must be a non-empty object."
        for field, expr in spec.items():
            if field.startswith("$"):
                return f"$project field '{field}' must be a plain field name."
            if expr in (1, 0):
                continue
            error = _check_expression(expr)
            if error:
                return error
        return None
    if op == "$unwind":
        if not isinstance(spec, str):
            return "$unwind must be a field path string, e.g. '$items'."
        if not spec.startswith("$"):
            return "$unwind path must start with '$'."
        return None
    return f"Unhandled pipeline stage '{op}'."


def _check_expression(expr: Any) -> str | None:
    """Validate a pipeline expression value: literals pass, ``$field`` paths and
    whitelisted ``$operator`` objects recurse, everything else ``$``-prefixed is
    rejected."""
    if isinstance(expr, dict):
        for key, value in expr.items():
            if isinstance(key, str) and key.startswith("$") and key not in _ALLOWED_EXPR_OPS:
                return f"Expression operator '{key}' is not allowed."
            error = _check_expression(value)
            if error:
                return error
        return None
    if isinstance(expr, list):
        for item in expr:
            error = _check_expression(item)
            if error:
                return error
        return None
    if isinstance(expr, str):
        if not expr.startswith("$"):
            return None  # literal string
        # Value position is always a field reference (e.g. "$close", "$year"),
        # so whitelisted expr-op names like "$sum" are fine here. Server-side
        # JS executors and anything that isn't a plain field path are not.
        if expr in _FORBIDDEN_OPERATORS:
            return f"Operator '{expr}' is not allowed here."
        if not _FIELD_PATH_RE.match(expr):
            return f"Invalid field path '{expr}'."
        return None
    return None  # numbers, booleans, None
