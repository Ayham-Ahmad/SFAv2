import re
import numexpr as ne
import pandas as pd
import numpy as np


def execute_math(
    source_query_index: int,
    columns: list[str],
    expression: str,
    prior_results: list[dict],
) -> dict:
    if not prior_results:
        return {"error": "No prior results to compute from."}

    prior, prior_index = _resolve_prior(prior_results, source_query_index, columns)

    if prior is None:
        available = ", ".join(
            str(i) + ":" + str(p.get("columns", []))
            for i, p in enumerate(prior_results)
            if "error" not in p
        ) or "none"
        return {"error": f"source_query_index {source_query_index} not found and no prior result contains columns {columns}. Available: {available}"}

    data = prior.get("data", [])
    if not data:
        return {"error": "Prior query returned no data."}

    df = pd.DataFrame(data)

    expr, mapping = _prepare_expression(expression, columns, df)

    try:
        result = ne.evaluate(
            expr,
            local_dict={name: df[real].values for name, real in mapping.items()},
        )
    except Exception as e:
        return {"error": f"Math evaluation failed: {e}"}

    if isinstance(result, np.ndarray):
        if result.ndim == 1:
            output = [{"result": float(v)} for v in result]
        else:
            output = result.tolist()
    else:
        output = [{"result": float(result)}]

    return {
        "data": output,
        "columns": ["result"],
        "row_count": len(output),
        "resolved_source_index": prior_index,
    }


def _resolve_prior(
    prior_results: list[dict],
    preferred_index: int,
    required_columns: list[str],
    exclude_indices: set[int] | None = None,
) -> tuple[dict | None, int | None]:
    """Find the best prior result, preferring the preferred_index but falling
    back to scanning all.

    ``exclude_indices`` lists prior-result positions already claimed by an
    earlier source in a comparison chart. The fallback skips them so two
    requested indices never collapse onto the same result (which would emit two
    identical series with no error).
    """
    prior_index = None
    exclude = set(exclude_indices or [])

    if not required_columns:
        if 0 <= preferred_index < len(prior_results) and preferred_index not in exclude:
            return prior_results[preferred_index], preferred_index
        for i in range(len(prior_results) - 1, -1, -1):
            if i not in exclude:
                prior_index = i
                break
        return (prior_results[prior_index] if prior_index is not None else None), prior_index

    req_set = set(required_columns)

    if 0 <= preferred_index < len(prior_results) and preferred_index not in exclude:
        p = prior_results[preferred_index]
        if "error" not in p:
            cols = set(p.get("columns") or [])
            if cols and req_set.issubset(cols):
                return p, preferred_index

    for i, p in enumerate(prior_results):
        if i == preferred_index or i in exclude or "error" in p:
            continue
        cols = set(p.get("columns") or [])
        if cols and req_set.issubset(cols):
            return p, i

    return None, None


def _prepare_expression(
    expression: str, columns: list[str], df: pd.DataFrame
) -> tuple[str, dict[str, str]]:
    """Sanitize the expression for numexpr and return (expr, name→column map).

    Column names that are not valid identifiers (e.g. a date column named
    "2024-09-30") are rewritten in the expression to safe aliases so numexpr
    does not parse them as arithmetic (2024 - 9 - 30) and choke on the leading
    zeros. The returned mapping drives the evaluation local_dict.
    """
    # Auto-detect _prev references in expression and inject into columns
    prev_cols = sorted(
        set(re.findall(r"\b(\w+_prev)\b", expression)),
        key=len,
    )
    for col in prev_cols:
        if col not in columns:
            base = col[:-5]
            if base in df.columns or base in columns:
                columns.append(col)

    missing = [c for c in columns if c not in df.columns and not c.endswith("_prev")]
    if missing:
        raise ValueError(f"Columns not found in result: {missing}")

    for col in columns:
        if col.endswith("_prev"):
            base = col[:-5]
            if base in df.columns:
                df[col] = df[base].shift(1)

    mapping: dict[str, str] = {}
    for col in columns:
        if col.isidentifier():
            mapping[col] = col
        else:
            mapping[f"__col_{len(mapping)}"] = col

    # Rewrite non-identifier column references in the expression to the safe
    # aliases (word-boundary, longest-first) so numexpr never parses a column
    # like "2024-09-30" as arithmetic.
    aliases = {real: safe for safe, real in mapping.items() if safe != real}
    if aliases:
        for real, safe in sorted(aliases.items(), key=lambda kv: len(kv[0]), reverse=True):
            expression = re.sub(rf"\b{re.escape(real)}\b", safe, expression)

    return expression, mapping
