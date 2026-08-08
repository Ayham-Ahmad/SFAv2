"""Deterministic financial-ratio calculator (SFAv2).

``financial_ratios`` computes standard ratios from a previous run_sql result by
looking up columns under their conventional names. It is the same engine family
as ``tools.math.execute_math`` (pandas + numexpr) but with pre-canned formulas,
so the model does not hand-write ratio expressions.
"""

import re

import numexpr as ne
import numpy as np
import pandas as pd

from .math import _resolve_prior

# Conventional-name aliases per ratio role. Matching is case-insensitive and
# ignores underscores/spaces so "Net Income", "net_income", "net income" all
# resolve to the same role.
ROLE_ALIASES: dict[str, set[str]] = {
    "revenue": {"revenue", "totalrevenue", "sales", "netsales", "turnover"},
    "cost_of_revenue": {"costoftorevenue", "costofgoodsold", "cogs", "cost"},
    "gross_profit": {"grossprofit", "grossincome"},
    "operating_income": {"operatingincome", "operatingprofit", "ebit"},
    "net_income": {"netincome", "netprofit", "profitaftertax", "earnings"},
    "total_assets": {"totalassets", "assets"},
    "total_liabilities": {"totalliabilities", "liabilities"},
    "total_equity": {"totalequity", "equity", "stockholdersequity", "bookvalue"},
    "total_debt": {"totaldebt", "debt", "longtermdebt"},
    "current_assets": {"currentassets", "totalcurrentassets"},
    "current_liabilities": {"currentliabilities", "totalcurrentliabilities"},
    "inventory": {"inventory", "inventories", "stock"},
}

# Each ratio: (roles, expression). "gross_margin" has two variants.
RATIO_FORMULAS: dict[str, tuple[list[str], list[tuple[str, str]]]] = {
    "gross_margin": (
        ["revenue", "gross_profit", "cost_of_revenue"],
        [
            ("gross_margin", "(gross_profit) / revenue * 100"),
            ("gross_margin", "(revenue - cost_of_revenue) / revenue * 100"),
        ],
    ),
    "operating_margin": (
        ["revenue", "operating_income"],
        [("operating_margin", "operating_income / revenue * 100")],
    ),
    "net_margin": (
        ["revenue", "net_income"],
        [("net_margin", "net_income / revenue * 100")],
    ),
    "current_ratio": (
        ["current_assets", "current_liabilities"],
        [("current_ratio", "current_assets / current_liabilities")],
    ),
    "quick_ratio": (
        ["current_assets", "current_liabilities", "inventory"],
        [("quick_ratio", "(current_assets - inventory) / current_liabilities")],
    ),
    "debt_to_equity": (
        ["total_debt", "total_equity"],
        [("debt_to_equity", "total_debt / total_equity")],
    ),
    "debt_ratio": (
        ["total_liabilities", "total_assets"],
        [("debt_ratio", "total_liabilities / total_assets")],
    ),
    "return_on_assets": (
        ["net_income", "total_assets"],
        [("return_on_assets", "net_income / total_assets * 100")],
    ),
    "return_on_equity": (
        ["net_income", "total_equity"],
        [("return_on_equity", "net_income / total_equity * 100")],
    ),
    "asset_turnover": (
        ["revenue", "total_assets"],
        [("asset_turnover", "revenue / total_assets")],
    ),
    "inventory_turnover": (
        ["cost_of_revenue", "inventory"],
        [("inventory_turnover", "cost_of_revenue / inventory")],
    ),
}

SUPPORTED_RATIOS = set(RATIO_FORMULAS)


def _normalize(name) -> str:
    return str(name).strip().lower().replace("_", "").replace(" ", "")


def _resolve_role(df: pd.DataFrame, role: str) -> str | None:
    target = {_normalize(a) for a in ROLE_ALIASES[role]}
    for column in df.columns:
        if _normalize(column) in target:
            return str(column)
    return None


def execute_ratios(
    source_query_index: int,
    ratios: list[str],
    prior_results: list[dict],
) -> dict:
    """Compute named ratios from a prior run_sql result.

    Returns a dict shaped like execute_math's result with an extra ``skipped``
    list for ratios whose input columns were not found.
    """
    if not prior_results:
        return {"error": "No prior results to compute from."}

    unknown = [r for r in ratios if r not in SUPPORTED_RATIOS]
    if unknown:
        return {"error": f"Unsupported ratios: {unknown}. Supported: {sorted(SUPPORTED_RATIOS)}"}

    prior, prior_index = _resolve_prior(prior_results, source_query_index, [])
    if prior is None:
        return {"error": f"source_query_index {source_query_index} not found in prior results."}

    data = prior.get("data", [])
    if not data:
        return {"error": "Prior query returned no data."}

    df = pd.DataFrame(data)
    if df.empty:
        return {"error": "Prior query returned no data."}

    computed: list[dict] = []
    columns: list[str] = []
    skipped: list[dict] = []

    for ratio in ratios:
        roles, variants = RATIO_FORMULAS[ratio]
        resolved = {role: _resolve_role(df, role) for role in roles}
        chosen_expression = None
        chosen_output = ratio
        for variant_output, expression in variants:
            if _expression_roles(expression, resolved) is not None:
                chosen_expression = expression
                chosen_output = variant_output
                break
        if chosen_expression is None:
            missing = [role for role, col in resolved.items() if col is None]
            skipped.append({"ratio": ratio, "reason": f"missing columns: {', '.join(missing)}"})
            continue
        # Substitute role tokens with the resolved column names so numexpr
        # receives real identifiers, then evaluate.
        expr, local_dict = _substitute_roles(chosen_expression, resolved, df)
        try:
            result = ne.evaluate(expr, local_dict=local_dict)
        except Exception as e:
            skipped.append({"ratio": ratio, "reason": f"evaluation failed: {e}"})
            continue
        output = []
        if isinstance(result, np.ndarray) and result.ndim == 1:
            for v in result:
                output.append(float(v) if v is not None else None)
        else:
            output = [float(result)]
        if output:
            if len(computed) == 0:
                computed = [dict() for _ in output]
            for i, value in enumerate(output):
                row = computed[i] if i < len(computed) else {}
                row[chosen_output] = value
                if i >= len(computed):
                    computed.append(row)
            if chosen_output not in columns:
                columns.append(chosen_output)

    if not computed:
        return {
            "error": f"No ratio could be computed. {_skipped_text(skipped)}",
            "resolved_source_index": prior_index,
        }

    return {
        "data": computed,
        "columns": columns,
        "row_count": len(computed),
        "resolved_source_index": prior_index,
        "skipped": skipped or None,
    }


def _expression_roles(expression: str, resolved: dict[str, str | None]) -> set[str] | None:
    """Roles that appear in the expression. Returns None when a role the
    expression needs is unresolved (column missing in the result)."""
    needed: set[str] = set()
    for role in resolved:
        if re.search(rf"\b{re.escape(role)}\b", expression):
            if resolved[role] is None:
                return None
            needed.add(role)
    return needed


def _substitute_roles(
    expression: str,
    resolved: dict[str, str | None],
    df: pd.DataFrame,
) -> tuple[str, dict]:
    """Replace role tokens with the resolved columns and build numexpr locals.

    Columns may contain spaces or other non-identifier characters (e.g. "Net
    Income"), so every resolved column is mapped to a safe token like ``_c0``
    before evaluation.
    """
    expr = expression
    local_dict: dict = {}
    token_map: dict[str, str] = {}
    counter = 0
    for role, column in resolved.items():
        if column is None:
            continue
        if not re.search(rf"\b{re.escape(role)}\b", expression):
            continue
        token = next((k for k, v in token_map.items() if v == column), None)
        if token is None:
            token = f"_c{counter}"
            counter += 1
            token_map[token] = column
        expr = re.sub(rf"\b{re.escape(role)}\b", token, expr)
        local_dict[token] = df[column].values
    return expr, local_dict


def _skipped_text(skipped: list[dict]) -> str:
    return "; ".join(f"{s['ratio']}: {s['reason']}" for s in skipped)
