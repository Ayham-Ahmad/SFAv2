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

    expr = _prepare_expression(expression, columns, df)

    try:
        result = ne.evaluate(expr, local_dict={c: df[c].values for c in columns if c in df.columns})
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
) -> tuple[dict | None, int | None]:
    """Find the best prior result, preferring the preferred_index but falling back to scanning all."""
    prior_index = None
    if not required_columns:
        if 0 <= preferred_index < len(prior_results):
            return prior_results[preferred_index], preferred_index
        prior_index = len(prior_results) - 1 if prior_results else None
        return (prior_results[-1] if prior_results else None), prior_index

    req_set = set(required_columns)

    if 0 <= preferred_index < len(prior_results):
        p = prior_results[preferred_index]
        if "error" not in p:
            cols = set(p.get("columns") or [])
            if cols and req_set.issubset(cols):
                return p, preferred_index

    for i, p in enumerate(prior_results):
        if i == preferred_index or "error" in p:
            continue
        cols = set(p.get("columns") or [])
        if cols and req_set.issubset(cols):
            return p, i

    return None, None


def _prepare_expression(expression: str, columns: list[str], df: pd.DataFrame) -> str:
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

    return expression
