import pandas as pd


def summarize_numeric(df: pd.DataFrame) -> dict:
    """Per-column min/max/mean for numeric columns of a result DataFrame.

    Shared by the SQL retrieval and MongoDB execution paths so both result
    shapes include the same summary.
    """
    numeric_cols = df.select_dtypes(include="number").columns.tolist()
    summary = {}
    for col in numeric_cols:
        summary[col] = {
            "min": float(df[col].min()),
            "max": float(df[col].max()),
            "mean": float(df[col].mean()),
        }
    return summary
