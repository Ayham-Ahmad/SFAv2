// Mirror of api/constants.py (GraphType, MetricFormat and their group sets).
//
// This is the frontend's single source of truth for chart types and axis
// formats. tests/unit/test_chart_enums_sync.py parses this file and fails if
// it drifts from the Python enums (in either direction) — keep both in sync.
// Do NOT hardcode chart-type / format lists elsewhere in the frontend.

export const GRAPH_TYPES = [
  "bar",
  "line",
  "pie",
  "area",
  "doughnut",
  "scatter",
  "candlestick",
  "bubble",
  "histogram",
  "box",
  "heatmap",
  "waterfall",
] as const;

export const METRIC_FORMATS = [
  "text",
  "currency",
  "percent",
  "number",
  "compact",
  "date",
  "duration",
] as const;

// ── Families (must mirror the frozenset class attrs on GraphType) ─────────────

export const AXES_TYPES: ReadonlySet<string> = new Set([
  "bar",
  "line",
  "area",
  "scatter",
  "candlestick",
  "bubble",
  "histogram",
  "box",
  "heatmap",
  "waterfall",
]);

export const PIE_LIKE: ReadonlySet<string> = new Set(["pie", "doughnut"]);

export const X2_SUPPORT: ReadonlySet<string> = new Set(["bar", "line", "area"]);

export const COMPARISON: ReadonlySet<string> = new Set(["line", "bar", "area"]);

export const OHLC_TYPES: ReadonlySet<string> = new Set(["candlestick"]);

export const SIZE_TYPES: ReadonlySet<string> = new Set(["bubble"]);

export const BINNED_TYPES: ReadonlySet<string> = new Set(["histogram"]);

export const GROUPED_TYPES: ReadonlySet<string> = new Set(["box"]);

export const MATRIX_TYPES: ReadonlySet<string> = new Set(["heatmap"]);

export const FLOATING_TYPES: ReadonlySet<string> = new Set(["waterfall"]);
