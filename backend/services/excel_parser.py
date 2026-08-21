"""Robust Excel parser for the SFA data pipeline.

Replaces the naive 'row 0 = headers' logic with header-row detection,
metadata extraction, category-row handling, and schema card generation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import pandas as pd


def _is_header_like(value: Any, max_len: int = 60) -> bool:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return False
    s = str(value).strip()
    if not s:
        return False
    try:
        float(s.replace(",", ""))
        return False
    except ValueError:
        pass
    return len(s) <= max_len


def detect_header_row(
    df_raw: pd.DataFrame,
    max_scan_rows: int = 15,
    min_nonnull_ratio: float = 0.4,
) -> tuple[int | None, float]:
    n_cols = df_raw.shape[1]
    if n_cols == 0:
        return None, -1.0

    best_idx, best_score = None, -1.0
    scan_limit = min(max_scan_rows, len(df_raw))

    for i in range(scan_limit):
        row = df_raw.iloc[i]
        non_null = row.notna().sum()
        non_null_ratio = non_null / n_cols
        if non_null_ratio < min_nonnull_ratio:
            continue

        non_null_vals = row.dropna()
        text_like = sum(_is_header_like(v) for v in non_null_vals)
        text_ratio = text_like / len(non_null_vals) if len(non_null_vals) else 0.0
        uniqueness = (
            non_null_vals.astype(str).nunique() / len(non_null_vals)
            if len(non_null_vals)
            else 0.0
        )

        score = non_null_ratio * 0.35 + text_ratio * 0.45 + uniqueness * 0.20

        if score > best_score:
            best_score, best_idx = score, i

    return best_idx, best_score


def extract_metadata(df_raw: pd.DataFrame, header_idx: int) -> dict[str, str]:
    metadata: dict[str, str] = {}
    for i in range(header_idx):
        row = df_raw.iloc[i].dropna()
        if row.empty:
            continue
        cell_text = " ".join(str(v).strip() for v in row.tolist())
        if ":" in cell_text:
            key, _, val = cell_text.partition(":")
            key, val = key.strip(), val.strip()
            if key:
                metadata[key] = val
                continue
        metadata[f"row_{i}"] = cell_text
    return metadata


def resolve_column_names(header_row: pd.Series) -> list[str]:
    seen: dict[str, int] = {}
    resolved: list[str] = []
    for i, raw in enumerate(header_row.tolist()):
        name = str(raw).strip() if pd.notna(raw) and str(raw).strip() else f"column_{i}"
        name = re.sub(r"\s+", " ", name)
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 0
        resolved.append(name)
    return resolved


def split_category_rows(
    df: pd.DataFrame, relative_threshold: float = 0.65
) -> pd.DataFrame:
    n_cols = df.shape[1]
    if n_cols == 0 or df.empty:
        df = df.copy()
        df["category"] = None
        return df

    non_null_ratio = df.notna().sum(axis=1) / n_cols
    median_ratio = non_null_ratio.median()
    if median_ratio == 0:
        df = df.copy()
        df["category"] = None
        return df

    is_category_row = non_null_ratio <= (median_ratio * relative_threshold)

    if is_category_row.mean() > 0.5 or is_category_row.sum() == 0:
        df = df.copy()
        df["category"] = None
        return df

    category_label = df.iloc[:, 0].where(is_category_row)
    df = df.copy()
    df["category"] = category_label.ffill()
    df = df.loc[~is_category_row].reset_index(drop=True)
    return df


def _is_numeric(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def coerce_types(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for col in df.columns:
        if col == "category":
            continue
        sample = df[col].dropna().astype(str).head(20)
        if sample.empty:
            continue

        date_hits = sample.str.match(r"^\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}$").sum()
        if date_hits / len(sample) > 0.7:
            df[col] = pd.to_datetime(df[col], dayfirst=True, errors="coerce")
            continue

        cleaned = sample.str.replace(r"[,\$٪%]", "", regex=True).str.strip()
        numeric_hits = cleaned.apply(lambda v: _is_numeric(v)).sum()
        if numeric_hits / len(sample) > 0.8:
            df[col] = pd.to_numeric(
                df[col].astype(str).str.replace(r"[,\$٪%]", "", regex=True),
                errors="coerce",
            )
    return df


def build_schema_card(
    table_name: str, df: pd.DataFrame, metadata: dict[str, str]
) -> dict:
    columns = []
    for col in df.columns:
        series = df[col]
        non_null = series.dropna()
        columns.append(
            {
                "name": col,
                "dtype": str(series.dtype),
                "null_pct": round(100 * (1 - len(non_null) / len(series)), 1)
                if len(series)
                else 0.0,
                "sample_values": [str(v) for v in non_null.unique()[:5].tolist()],
            }
        )
    return {
        "table_name": table_name,
        "row_count": len(df),
        "metadata": metadata,
        "columns": columns,
    }


@dataclass
class ParsedSheet:
    table_name: str
    dataframe: pd.DataFrame
    metadata: dict[str, str] = field(default_factory=dict)
    header_score: float = 0.0


def parse_excel_sheet(path: str, sheet_name: str) -> ParsedSheet:
    df_raw = pd.read_excel(path, sheet_name=sheet_name, header=None)

    header_idx, score = detect_header_row(df_raw)
    if header_idx is None:
        header_idx, score = 0, 0.0

    columns = resolve_column_names(df_raw.iloc[header_idx])
    metadata = extract_metadata(df_raw, header_idx)

    data = df_raw.iloc[header_idx + 1 :].reset_index(drop=True)
    data.columns = columns
    data = data.dropna(how="all")
    data = split_category_rows(data)
    data = coerce_types(data)

    table_name = re.sub(r"\W+", "_", sheet_name).strip("_").lower() or "sheet"
    return ParsedSheet(
        table_name=table_name,
        dataframe=data,
        metadata=metadata,
        header_score=score,
    )
