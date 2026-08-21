import { confirmDoubleAction, fetchJSON, getCsrfToken } from "./base.js";
import {
    AXES_TYPES,
    BINNED_TYPES,
    FLOATING_TYPES,
    GROUPED_TYPES,
    PIE_LIKE,
} from "./chart_enums.js";
import type { ChartConfig, ChartInstance, FormatSpec, PinnedGraph } from "./types.js";

declare const Chart: any;

// ── Panel registry (one per graph container) ─────────────────────────────────

interface GraphPanel {
    charts: ChartInstance[];
}

const panels = new Map<HTMLElement, GraphPanel>();

function panelFor(container: HTMLElement): GraphPanel {
    let p = panels.get(container);
    if (!p) {
        p = { charts: [] };
        panels.set(container, p);
    }
    return p;
}

// ── Compact text mode ─────────────────────────────────────────────────────────
// Strips canvas text (axis tick labels, axis titles, legend) when many graphs
// are shown per row, so charts can be watched at a glance. CSS handles the card
// text (title/source/interval); Chart.js text lives on the canvas and must be
// toggled through options.
let chartTextMinMode = false;

export function setChartTextMinMode(enabled: boolean): void {
    chartTextMinMode = enabled;
    for (const p of panels.values()) {
        for (const c of p.charts) {
            const anyC: any = c;
            if (!anyC?.options) continue;
            applyTextMinModeOptions(anyC.options);
            anyC.update?.("none");
        }
    }
}

function applyTextMinModeOptions(options: any): void {
    const scales = options?.scales;
    if (scales) {
        for (const key of Object.keys(scales)) {
            const s = scales[key];
            if (!s) continue;
            if (s.ticks) {
                if (s.ticks._storedDisplay === undefined) s.ticks._storedDisplay = s.ticks.display ?? true;
                s.ticks.display = chartTextMinMode ? false : s.ticks._storedDisplay;
            }
            if (s.title) {
                if (s.title._storedDisplay === undefined) s.title._storedDisplay = s.title.display ?? false;
                s.title.display = chartTextMinMode ? false : s.title._storedDisplay;
            }
        }
    }
    const legend = options?.plugins?.legend;
    if (legend) {
        if (legend._storedDisplay === undefined) legend._storedDisplay = legend.display ?? false;
        legend.display = chartTextMinMode ? false : legend._storedDisplay;
    }
}

function cssVar(name: string): string {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

// Diverging blue -> amber -> red ramp for heatmap cells. A low value renders
// cool/blue, mid values amber, and high values hot/red, so relative intensity
// is legible per row.
const HEAT_STOPS: [number, number, number][] = [
    [13, 110, 253],
    [255, 193, 7],
    [220, 53, 69],
];
function heatRamp(t: number): string {
    const x = Math.min(Math.max(t, 0), 1) * (HEAT_STOPS.length - 1);
    const i = Math.min(Math.floor(x), HEAT_STOPS.length - 2);
    const f = x - i;
    const c = (k: number) => Math.round(HEAT_STOPS[i][k] + (HEAT_STOPS[i + 1][k] - HEAT_STOPS[i][k]) * f);
    return `rgb(${c(0)}, ${c(1)}, ${c(2)})`;
}

// ── Value formatting (currency / percent / date / compact / number) ──────────

function parseDateValue(value: unknown): Date | null {
    if (value === null || value === undefined || value === "") return null;
    if (typeof value === "number") {
        // Treat as epoch: 10-digit seconds or 13-digit milliseconds.
        const d = Math.abs(value) < 1e11 ? new Date(value * 1000) : new Date(value);
        return isNaN(d.getTime()) ? null : d;
    }
    const str = String(value).trim();
    if (!str) return null;
    const d = new Date(str.replace(" ", "T"));
    if (!isNaN(d.getTime())) return d;
    const n = Number(str);
    if (Number.isFinite(n) && str !== "") return parseDateValue(n);
    return null;
}

function formatDuration(days: number): string {
    if (!Number.isFinite(days)) return String(days);
    const sign = days < 0 ? "-" : "";
    const abs = Math.abs(days);
    const years = Math.floor(abs / 365);
    const months = Math.floor((abs % 365) / 30);
    const remDays = Math.round(abs % 30);
    const parts: string[] = [];
    if (years) parts.push(`${years}Y`);
    if (months) parts.push(`${months}M`);
    if (remDays || parts.length === 0) parts.push(`${remDays}d`);
    return sign + parts.join(" ");
}

export function formatChartValue(value: unknown, format: FormatSpec | string | undefined): string {
    let fmt: string | undefined;
    let opts: { signed?: boolean; currency?: string; unit?: string } = {};
    if (format && typeof format === "object") {
        fmt = format.type;
        opts = format;
    } else {
        fmt = format;
    }
    if (!fmt || fmt === "text") return String(value ?? "");
    if (typeof value === "object") return String(value ?? "");
    const num = Number(value);
    const isNum = Number.isFinite(num);
    let out: string;
    switch (fmt) {
        case "number":
            out = isNum ? num.toLocaleString("en-US", { maximumFractionDigits: 1 }) : String(value);
            break;
        case "compact":
            out = isNum
                ? new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(num)
                : String(value);
            break;
        case "currency":
            out = isNum
                ? new Intl.NumberFormat("en-US", {
                      style: "currency", currency: opts.currency || "USD",
                      minimumFractionDigits: 2, maximumFractionDigits: 2,
                  }).format(num)
                : String(value);
            break;
        case "percent":
            // Percent data is usually a fraction (0.64 → "64%"), but some
            // sources (e.g. MongoDB) store already-scaled percents (14.36 →
            // "14.4%" instead of the wrong "1436%").
            {
                const scaled = isNum && Math.abs(num) > 1 ? num / 100 : num;
                out = isNum
                    ? new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 1 }).format(scaled)
                    : String(value);
                break;
            }
        case "date": {
            const d = parseDateValue(value);
            out = d ? d.toLocaleDateString("en-US", { year: "numeric", month: "short" }) : String(value);
            break;
        }
        case "duration":
            // Duration data is a number of days → "1Y 2M 3d".
            out = isNum ? formatDuration(num) : String(value);
            break;
        default:
            out = String(value);
            break;
    }
    if (isNum && opts.signed && num > 0) out = "+" + out;
    if (opts.unit) out = out + " " + opts.unit;
    return out;
}

function tickFormatCallback(format: FormatSpec | string | undefined): ((v: unknown) => string) | undefined {
    if (!format) return undefined;
    return (v: unknown) => formatChartValue(v, format);
}

// Category-axis tick label. Chart.js passes the tick INDEX (not the label) to
// category-axis callbacks, so we resolve the label from the axis's own label
// array. Applies the "every N points" skip, then the value format if any.
// Blank labels (e.g. x2 labels blanked server-side) render as empty space.
function axisTickCallback(
    format: FormatSpec | string | undefined,
    everyN: number,
    labelsArr: unknown[] | undefined,
): (_v: unknown, i: number) => string {
    const fmt = tickFormatCallback(format);
    return (_v: unknown, i: number) => {
        const label = labelsArr && labelsArr[i] !== undefined ? labelsArr[i] : "";
        if (label === "" || label === null || label === undefined) return "";
        if (everyN > 1 && i % everyN !== 0) return "";
        return fmt ? fmt(label) : String(label);
    };
}

// ── Shared chart building ────────────────────────────────────────────────────

export function buildChartJsConfig(g: ChartConfig): Record<string, any> {
    const accentRgb = cssVar("--accent-primary-rgb");
    const gridColor = `rgba(${accentRgb}, 0.12)`;
    const textColor = cssVar("--text-secondary");
    const accentColor = cssVar("--accent-primary");
    const baseColor = cssVar("--bg-base");

    const labels = g.labels || [];
    const datasets = g.datasets || [];
    const axis = g.axis_labels || {};
    const opts = g.options || {};

    let chartType = g.chart_type;
    if (chartType === "area") chartType = "line";
    if (BINNED_TYPES.has(chartType) || FLOATING_TYPES.has(chartType)) chartType = "bar";
    if (GROUPED_TYPES.has(chartType)) chartType = "boxplot";

    const colors = ["#ffc107", "#198754", "#0d6efd", "#dc3545", "#6f42c1", "#fd7e14", "#20c997", "#d63384"];
    const isSingle = datasets.length <= 1;

    // Heatmap cells are colored by their relative v value per matrix row (each
    // value_column/metric gets its own min..max range). Global normalization
    // would crush mixed-scale rows (billions of revenue vs 0.3 margins) into a
    // single flat color, so every cell stays within its row's range instead.
    const rowBounds = new Map<string, { min: number; max: number }>();
    if (chartType === "heatmap") {
        for (const ds of datasets) {
            for (const p of (ds.values || [])) {
                if (typeof p === "object" && p !== null && "v" in p && "col" in p) {
                    const v = (p as { v: number; col: string }).v;
                    const col = (p as { v: number; col: string }).col;
                    if (typeof v !== "number" || !col) continue;
                    const b = rowBounds.get(col) || { min: Infinity, max: -Infinity };
                    if (v < b.min) b.min = v;
                    if (v > b.max) b.max = v;
                    rowBounds.set(col, b);
                }
            }
        }
        for (const b of rowBounds.values()) {
            if (b.min === b.max) b.max = b.min + 1;
        }
    }

    const chartDatasets = datasets.map((ds, i) => {
        const ci = colors[i % colors.length];
        const d: Record<string, unknown> = { label: ds.label || "Value", data: ds.values || [] };

        if (ds.axis === "y2") d.yAxisID = "y2";

        if (chartType === "line") {
            const multi = datasets.length > 1;
            d.borderColor = multi ? ci : accentColor;
            d.borderWidth = 2;
            d.tension = opts.smooth ? 0.3 : 0;
            d.fill = opts.fill_area ? true : false;
            d.pointRadius = opts.show_points ? 3 : 0;
            d.pointBackgroundColor = multi ? ci : accentColor;
            d.backgroundColor = opts.fill_area ? `rgba(${accentRgb}, 0.15)` : "transparent";
        } else if (chartType === "bar") {
            d.backgroundColor = isSingle ? accentColor : ci;
            d.borderColor = isSingle ? accentColor : ci;
            d.borderWidth = 1;
        } else if (chartType === "pie" || chartType === "doughnut") {
            d.backgroundColor = labels.map((_, j) => colors[j % colors.length]);
            d.borderColor = baseColor;
            d.borderWidth = 2;
        } else if (chartType === "scatter") {
            d.backgroundColor = accentColor;
            d.pointRadius = 4;
            d.borderColor = accentColor;
        } else if (chartType === "bubble") {
            d.backgroundColor = isSingle ? accentColor : ci;
            d.borderColor = isSingle ? accentColor : ci;
            d.pointRadius = 4;
        } else if (chartType === "candlestick") {
            d.type = ds.type || "candlestick";
            d.parsing = false;
            d.borderColor = isSingle ? accentColor : ci;
            if (d.type === "candlestick") {
                d.backgroundColor = (ctx: any) => {
                    const r = ctx?.raw;
                    if (!r || typeof r !== "object" || r.c === undefined || r.o === undefined) return "transparent";
                    return r.c >= r.o ? "rgba(25, 135, 84, 0.6)" : "rgba(220, 53, 69, 0.6)";
                };
            } else {
                // Volume bars ride on the y2 axis.
                d.backgroundColor = `rgba(${accentRgb}, 0.35)`;
                d.borderWidth = 1;
            }
        } else if (chartType === "boxplot") {
            d.type = "boxplot";
            d.backgroundColor = isSingle ? accentColor : ci;
            d.borderColor = isSingle ? accentColor : ci;
            d.borderWidth = 1;
        } else if (chartType === "heatmap") {
            d.type = "matrix";
            d.borderWidth = 1;
            d.borderColor = baseColor;
            const nCols = labels.length || 1;
            const nRows = (axis.y_labels || []).length || 1;
            d.width = (ctx: any) => ((ctx.chart.chartArea?.width || 300) / nCols) - 1;
            d.height = (ctx: any) => ((ctx.chart.chartArea?.height || 200) / nRows) - 1;
            d.backgroundColor = (ctx: any) => {
                const v = ctx?.raw?.v;
                if (typeof v !== "number") return "rgba(0, 0, 0, 0)";
                const b = ctx?.raw?.col ? rowBounds.get(ctx.raw.col) : null;
                if (!b) return "rgba(0, 0, 0, 0)";
                const t = Math.min(Math.max((v - b.min) / (b.max - b.min || 1), 0), 1);
                return heatRamp(t);
            };
        }

        return d;
    });

    const config: Record<string, any> = {
        type: chartType,
        data: { labels: chartType === "scatter" || chartType === "bubble" ? [] : labels, datasets: chartDatasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    display: PIE_LIKE.has(g.chart_type) ||
                        datasets.length > 1,
                    labels: { color: textColor, font: { family: "monospace", size: 11 } },
                },
            },
        },
    };

    // Per-axis value formats (currency/percent/date/...) driving tick labels.
    const formats = (opts.formats || {}) as Record<string, FormatSpec | string | undefined>;
    const everyN = Number(opts.x_every_n) || 0;
    const isAxesChart = AXES_TYPES.has(g.chart_type) &&
        g.chart_type !== "scatter" && g.chart_type !== "bubble" && g.chart_type !== "heatmap";

    if (isAxesChart) {
        config.options.scales = {
            x: {
                // The financial plugin defaults to a timeseries x scale; our
                // candlestick points are index-based so force a category axis.
                type: chartType === "candlestick" ? "category" : undefined,
                title: { display: !!axis.x, text: axis.x || "" },
                ticks: {
                    color: textColor, font: { family: "monospace", size: 10 }, maxRotation: 45,
                    callback: axisTickCallback(formats.x, everyN, labels),
                },
                grid: { color: gridColor },
            },
            y: {
                title: { display: !!axis.y, text: axis.y || "" },
                ticks: {
                    color: textColor, font: { family: "monospace", size: 10 },
                    callback: tickFormatCallback(formats.y),
                },
                grid: { color: gridColor },
            },
        };
        if (axis.y2) {
            config.options.scales.y2 = {
                position: "right",
                title: { display: true, text: axis.y2 || "" },
                ticks: {
                    color: textColor, font: { family: "monospace", size: 10 },
                    callback: tickFormatCallback(formats.y2),
                },
                grid: { drawOnChartArea: false },
            };
        }
        if (axis.x2 && !opts.horizontal) {
            config.options.scales.x2 = {
                position: "top",
                title: { display: true, text: axis.x2 || "" },
                labels: axis.x2_labels || [],
                ticks: {
                    color: textColor, font: { family: "monospace", size: 10 }, maxRotation: 45,
                    callback: axisTickCallback(formats.x2, 0, axis.x2_labels || labels),
                },
                grid: { drawOnChartArea: false },
            };
        }
    } else if (chartType === "scatter" || chartType === "bubble") {
        config.options.scales = {
            x: {
                type: "linear", position: "bottom",
                title: { display: !!axis.x, text: axis.x || "" },
                ticks: {
                    color: textColor, font: { family: "monospace", size: 10 },
                    callback: tickFormatCallback(formats.x),
                },
                grid: { color: gridColor },
            },
            y: {
                title: { display: !!axis.y, text: axis.y || "" },
                ticks: {
                    color: textColor, font: { family: "monospace", size: 10 },
                    callback: tickFormatCallback(formats.y),
                },
                grid: { color: gridColor },
            },
        };
        if (axis.y2) {
            config.options.scales.y2 = {
                position: "right",
                title: { display: true, text: axis.y2 || "" },
                ticks: {
                    color: textColor, font: { family: "monospace", size: 10 },
                    callback: tickFormatCallback(formats.y2),
                },
                grid: { drawOnChartArea: false },
            };
        }
    } else if (chartType === "heatmap") {
        // chartjs-chart-matrix requires LINEAR x/y scales; tick callbacks map
        // the numeric cell coordinates back to the x labels / row names.
        const yRowLabels = axis.y_labels || [];
        const heatTick = (arr: unknown[]) => (v: unknown): string => {
            const idx = Number(v);
            const label = arr[idx];
            return label === "" || label === null || label === undefined ? "" : String(label);
        };
        config.options.scales = {
            x: {
                type: "linear", position: "bottom", offset: true,
                title: { display: !!axis.x, text: axis.x || "" },
                ticks: {
                    color: textColor, font: { family: "monospace", size: 10 },
                    callback: heatTick(labels),
                },
                grid: { color: gridColor },
            },
            y: {
                type: "linear", offset: true,
                title: { display: !!axis.y, text: axis.y || "" },
                ticks: {
                    color: textColor, font: { family: "monospace", size: 10 },
                    callback: heatTick(yRowLabels),
                },
                grid: { color: gridColor },
            },
        };
    }

    if (g.chart_type === "bar" && opts.horizontal) {
        config.options.indexAxis = "y";
        if (config.options.scales && config.options.scales.x && config.options.scales.y) {
            const xTitle = config.options.scales.x.title;
            const yTitle = config.options.scales.y.title;
            config.options.scales.x.title = { display: !!axis.y, text: axis.y || "" };
            config.options.scales.y.title = { display: !!axis.x, text: axis.x || "" };
            // In horizontal mode the value axis is now x (was y): re-format it.
            config.options.scales.x.ticks.callback = tickFormatCallback(formats.y);
            // The category axis (original x labels) is now y: keep the every-N skip.
            config.options.scales.y.ticks.callback = axisTickCallback(formats.x, everyN, labels);
        }
        if (config.options.scales) delete config.options.scales.x2;
    }

    if (g.chart_type === "pie" && opts.show_donut) {
        config.type = "doughnut";
    }

    if ((g.chart_type === "area" || g.chart_type === "bar") && opts.stacked && config.options.scales) {
        const s = config.options.scales;
        if (s.x) s.x.stacked = true;
        if (s.y) s.y.stacked = true;
    }

    // Tooltips format values per axis format.
    const tooltipFormat = (ctx: any): string => {
        const ds: any = ctx?.dataset || {};
        const gt = g.chart_type;
        let fmt: FormatSpec | string | undefined;
        if (ds.yAxisID === "y2") fmt = formats.y2;
        else if (ds.yAxisID === "y" || !ds.yAxisID) fmt = formats.y;
        const label = ds.label ? String(ds.label) + ": " : "";
        const raw = ctx?.raw;

        if (gt === "candlestick" && ds.type === "candlestick") {
            if (!raw || typeof raw !== "object") return label + String(raw ?? "");
            const f = (v: unknown) => formatChartValue(v, fmt);
            return label + `O ${f(raw.o)}  H ${f(raw.h)}  L ${f(raw.l)}  C ${f(raw.c)}`;
        }
        if (gt === "box") {
            if (!raw || typeof raw !== "object") return label + String(raw ?? "");
            const f = (v: unknown) => formatChartValue(v, fmt);
            const parts = [
                `min ${f(raw.min)}`, `q1 ${f(raw.q1)}`, `median ${f(raw.median)}`,
                `q3 ${f(raw.q3)}`, `max ${f(raw.max)}`,
            ];
            if (Array.isArray(raw.outliers) && raw.outliers.length) {
                parts.push(`outliers ${raw.outliers.map(f).join(", ")}`);
            }
            return label + parts.join(" · ");
        }
        if (gt === "heatmap") {
            if (!raw || typeof raw !== "object") return label + String(raw ?? "");
            return label + `${raw.col ?? ""} ${formatChartValue(raw.v, fmt)}`;
        }
        if (gt === "bubble") {
            if (!raw || typeof raw !== "object") return label + String(raw ?? "");
            return label + formatChartValue(raw.y, fmt) + `  (r ${raw.r})`;
        }
        if (gt === "waterfall" && Array.isArray(raw) && raw.length === 2) {
            // Floating bars: [from, to]; surface the running total (top value).
            return label + formatChartValue(raw[1], fmt);
        }

        let val = raw;
        if (val && typeof val === "object") val = (val as { y?: unknown }).y ?? val;
        return label + formatChartValue(val, fmt);
    };
    config.options.plugins.tooltip = {
        callbacks: {
            label: tooltipFormat,
            title: (items: any[]): string => {
                if (!items.length) return "";
                const i = items[0].dataIndex;
                const main = String(g.labels?.[i] ?? "");
                // Show the secondary-x value (e.g. year) with the main label so
                // hover never loses which group a bar belongs to.
                const extra = axis.x2_values && axis.x2_values[i] !== undefined && axis.x2_values[i] !== ""
                    ? String(axis.x2_values[i])
                    : "";
                return extra && main && extra !== main ? `${main} · ${extra}` : main || extra;
            },
        },
    };

    // Charts built while compact mode is active get their canvas text hidden
    // from the start (live refreshes rebuild charts, so this must be read here
    // rather than only when the mode flag toggles).
    if (chartTextMinMode) applyTextMinModeOptions(config.options);

    return config;
}

export function buildGraphSourceCaption(g: ChartConfig): HTMLElement | null {
    const prov = g.provenance || {};

    const cap = document.createElement("div");
    cap.className = "graph-card-source";

    const sources = prov.sources && prov.sources.length ? prov.sources : null;

    if (sources) {
        const line1 = document.createElement("div");
        line1.className = "graph-card-source-labels";
        line1.textContent = "Source: " +
            sources.map((s) => s.label || (s.tables || []).join(", ") || "source").join(" · ");
        cap.appendChild(line1);

        // Hover tooltip: a table of database | tables per source.
        const tip = document.createElement("div");
        tip.className = "graph-card-source-tooltip";
        const table = document.createElement("table");
        table.className = "graph-card-source-tooltip-table";
        const thead = document.createElement("thead");
        const headRow = document.createElement("tr");
        const thDb = document.createElement("th");
        thDb.textContent = "Database";
        const thTabs = document.createElement("th");
        thTabs.textContent = "Tables";
        headRow.appendChild(thDb);
        headRow.appendChild(thTabs);
        thead.appendChild(headRow);
        table.appendChild(thead);
        const tbody = document.createElement("tbody");
        for (const s of sources) {
            const tr = document.createElement("tr");
            const tdDb = document.createElement("td");
            tdDb.textContent = s.label || "Source";
            const tdTabs = document.createElement("td");
            tdTabs.textContent = (s.tables || []).join(", ") || "—";
            tr.appendChild(tdDb);
            tr.appendChild(tdTabs);
            tbody.appendChild(tr);
        }
        table.appendChild(tbody);
        tip.appendChild(table);
        cap.appendChild(tip);
    } else {
        const parts: string[] = [];
        if (prov.tables?.length) parts.push(prov.tables.join(", "));
        if (prov.columns?.length) parts.push(prov.columns.join(", "));

        if (parts.length) {
            const line1 = document.createElement("div");
            line1.textContent = "Source: " + parts.join(" · ");
            cap.appendChild(line1);
        }
    }

    const desc = g.description || "";
    if (desc) {
        const line2 = document.createElement("div");
        line2.className = "graph-card-source-snippet";
        line2.textContent = desc;
        cap.appendChild(line2);
    }

    return cap.children.length ? cap : null;
}

// Plan-limit overlay. Once a company's plan-limit grace period has expired,
// every graph card gets a translucent layer on top so the charts stay readable
// but are visibly flagged with the chat-block message. No-op during the grace
// period (nothing shows until the block is actually active).
export function applyPlanBlockOverlay(card: HTMLElement, message: string | null | undefined): void {
    let overlay = card.querySelector<HTMLElement>(".graph-card-plan-block");
    if (!message) {
        overlay?.remove();
        return;
    }
    if (!overlay) {
        overlay = document.createElement("div");
        overlay.className = "graph-card-plan-block";
        const inner = document.createElement("div");
        inner.className = "graph-card-plan-block-inner";
        const icon = document.createElement("div");
        icon.className = "graph-card-plan-block-icon";
        icon.textContent = "\u26A0";
        const msg = document.createElement("div");
        msg.className = "graph-card-plan-block-msg";
        inner.appendChild(icon);
        inner.appendChild(msg);
        overlay.appendChild(inner);
        card.appendChild(overlay);
    }
    const msgEl = overlay.querySelector<HTMLElement>(".graph-card-plan-block-msg");
    if (msgEl && msgEl.textContent !== message) msgEl.textContent = message;
}

export function graphSignature(g: ChartConfig): string {
    const labels = g.labels || [];
    const dss = (g.datasets || []).map((d) => `${d.label || ""}:${(d.values || []).join(",")}`).join("|");
    return [g.title || "", g.chart_type, (g.description || "").slice(0, 80), labels.join("|"), dss].join("::");
}

// ── Live (re-runnable) session graphs ────────────────────────────────────────
// A saved agent graph built from a re-runnable query can be refreshed from its
// source by the LIVE toggle.  All session graphs share a single SSE connection
// to /api/graphs/session/live; the server materializes and diffs on each tick,
// pushing only changed graphs.  The per-card toggle adds/removes the graph
// from a live set — the SSE handler only re-renders cards in the set.

const LIVE_INTERVAL_MIN_S = 1;
const LIVE_INTERVAL_MAX_S = 3600;

export interface LiveGraphEntry {
    card: HTMLElement;
    titleEl: HTMLElement;
    canvas: HTMLCanvasElement;
    chart: ChartInstance;
    btn: HTMLButtonElement;
    descEl: HTMLElement | null;
    /** Current live poll period for this graph, in milliseconds. */
    intervalMs: number;
    /** The card's interval input, if one was built (live-capable cards). */
    intervalInput?: HTMLInputElement | null;
    /** Bordered wrapper holding the interval input + "s" unit. */
    intervalWrap?: HTMLElement | null;
    /** Manual one-shot refresh button (hidden while live is on). */
    refreshBtn?: HTMLButtonElement | null;
    /** The chart array tracking this card's instances (panel or page-wide). */
    chartsArr?: ChartInstance[] | null;
}

const liveGraphIds = new Set<string>();
const sessionEntries = new Map<string, LiveGraphEntry>();
let sessionEventSource: EventSource | null = null;

export function stopLiveGraph(id: string): void {
    liveGraphIds.delete(id);
    const entry = sessionEntries.get(id);
    if (entry) {
        entry.btn.classList.remove("active");
        entry.btn.title = "Start live refresh from this chart's source query";
        if (entry.refreshBtn) entry.refreshBtn.style.display = "";
    }
}

export function stopAllLiveGraphs(): void {
    liveGraphIds.clear();
    sessionEntries.clear();
}


function reRenderSessionGraph(g: ChartConfig, force = false): void {
    const id = String(g.graph_id ?? "");
    const entry = sessionEntries.get(id);
    if (!entry || !entry.card.isConnected) return;

    applyPlanBlockOverlay(entry.card, g.plan_notice);

    if (!force && !liveGraphIds.has(id)) return;

    if (g.state === "error" || g.state === "not configured") {
        try { entry.chart.destroy(); } catch { /* already destroyed */ }
        const chartsArr = entry.chartsArr ?? [];
        const idx = chartsArr.indexOf(entry.chart);
        if (idx >= 0) chartsArr.splice(idx, 1);
        entry.card.remove();
        sessionEntries.delete(id);
        _disconnectCount++;
        if (typeof _onDisconnectChange === "function") _onDisconnectChange(_disconnectCount);
        return;
    }

    const holder = entry.canvas.parentElement;
    if (!holder) return;
    holder.querySelector(".graph-card-error")?.remove();
    entry.canvas.style.display = "";

    const chartsArr = entry.chartsArr ?? [];
    const oldIdx = chartsArr.indexOf(entry.chart);
    try { entry.chart.destroy(); } catch { /* already destroyed */ }
    entry.chart = { destroy() {} };
    try {
        entry.chart = new Chart(entry.canvas, buildChartJsConfig(g));
    } catch { /* leave blank; next push retries */ }
    if (oldIdx >= 0) chartsArr[oldIdx] = entry.chart;
    entry.titleEl.textContent = g.title || g.chart_type + " chart";
    if (entry.descEl) entry.descEl.textContent = g.description || "";

    const freshMs = pickLiveIntervalMs(g);
    if (freshMs !== entry.intervalMs) {
        entry.intervalMs = freshMs;
        if (entry.intervalInput) entry.intervalInput.value = String(freshMs / 1000);
    }
}

async function oneShotRefresh(id: string): Promise<void> {
    const entry = sessionEntries.get(id);
    if (!entry) return;
    try {
        const res = await fetch(`/api/graphs/session/${id}/materialize`, {
            method: "POST",
            credentials: "include",
            headers: { "X-CSRF-Token": getCsrfToken() },
        });
        if (!(window as any).requireAuth(res)) return;
        if (!res.ok) return;
        const payload = await res.json();
        const g = payload?.data?.graph;
        if (!g) return;
        reRenderSessionGraph(g, true);
    } catch { /* ignore */ }
}

function pickLiveIntervalMs(g: ChartConfig): number {
    const s = Number(g.live_poll_seconds ?? g.live_poll_default ?? 15);
    const v = Math.round(s);
    if (!Number.isFinite(v) || v <= 0) return 15000;
    return Math.min(LIVE_INTERVAL_MAX_S, Math.max(LIVE_INTERVAL_MIN_S, v)) * 1000;
}

async function patchLiveInterval(id: string, seconds: number | null): Promise<void> {
    try {
        const res = await fetch(`/api/graphs/${id}/live-interval`, {
            method: "PATCH",
            credentials: "include",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": getCsrfToken() },
            body: JSON.stringify({ seconds }),
        });
        if (!(window as any).requireAuth(res)) return;
        if (!res.ok) return;
    } catch { /* ignore */ }
}

export function startLiveGraph(id: string, entry: LiveGraphEntry): void {
    liveGraphIds.add(id);
    entry.btn.classList.add("active");
    entry.btn.title = "Live refresh on — click to stop";
    if (entry.refreshBtn) entry.refreshBtn.style.display = "none";
}

/** One-shot refresh of every rendered live-capable graph card. */
export async function refreshAllGraphs(): Promise<void> {
    const ids = Array.from(sessionEntries.keys()).filter((id) => {
        const e = sessionEntries.get(id);
        return !!e && e.card.isConnected;
    });
    await Promise.all(ids.map((id) => oneShotRefresh(id)));
}

/**
 * Toggle live refresh for every rendered live-capable graph card.
 * Returns true when they are now ALL live, false when all stopped.
 */
export function liveAllGraphs(): boolean {
    const ids = Array.from(sessionEntries.keys()).filter((id) => {
        const e = sessionEntries.get(id);
        return !!e && e.card.isConnected;
    });
    if (ids.length === 0) return false;
    const active = ids.filter((id) => liveGraphIds.has(id)).length;
    if (active === ids.length) {
        for (const id of ids) stopLiveGraph(id);
        return false;
    }
    for (const id of ids) {
        const e = sessionEntries.get(id);
        if (e && !liveGraphIds.has(id)) startLiveGraph(id, e);
    }
    return true;
}

export function buildLiveToggle(g: ChartConfig, entry: LiveGraphEntry): HTMLElement | null {
    if (!g.can_live || g.graph_id == null) return null;
    const id = String(g.graph_id);
    const wrap = document.createElement("span");
    wrap.className = "graph-card-live-wrap";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "graph-card-live";
    btn.title = "Start live refresh from this chart's source query";
    btn.textContent = "\u25C9";
    btn.setAttribute("aria-label", "Toggle live refresh");
    btn.addEventListener("click", () => {
        if (liveGraphIds.has(id)) stopLiveGraph(id);
        else startLiveGraph(id, entry);
    });

    const refreshBtn = document.createElement("button");
    refreshBtn.type = "button";
    refreshBtn.className = "graph-card-refresh";
    refreshBtn.title = "Refresh this chart from its source query now";
    const refreshIcon = document.createElement("span");
    refreshIcon.className = "graph-card-refresh-icon";
    refreshIcon.textContent = "\u21BB";
    refreshBtn.appendChild(refreshIcon);
    refreshBtn.addEventListener("click", () => {
        if (liveGraphIds.has(id) || refreshBtn.classList.contains("refreshing")) return;
        refreshBtn.classList.add("refreshing");
        refreshBtn.disabled = true;
        void oneShotRefresh(id).finally(() => {
            refreshBtn.classList.remove("refreshing");
            refreshBtn.disabled = false;
        });
    });
    entry.refreshBtn = refreshBtn;

    entry.intervalMs = pickLiveIntervalMs(g);

    const intWrap = document.createElement("span");
    intWrap.className = "graph-card-live-interval-wrap";
    const secInput = document.createElement("input");
    secInput.type = "number";
    secInput.min = String(LIVE_INTERVAL_MIN_S);
    secInput.max = String(LIVE_INTERVAL_MAX_S);
    secInput.className = "graph-card-live-interval";
    secInput.title = "Live refresh interval (seconds) — overrides the global default";
    secInput.value = String(entry.intervalMs / 1000);
    secInput.addEventListener("change", () => {
        const raw = secInput.value.trim() === "" ? 0 : Math.round(Number(secInput.value));
        if (!Number.isFinite(raw)) {
            secInput.value = String(entry.intervalMs / 1000);
            return;
        }
        if (raw === 0) {
            const def = (g.live_poll_default ?? 15) as number;
            secInput.value = String(def);
            entry.intervalMs = def * 1000;
            void patchLiveInterval(id, null);
        } else {
            const v = Math.max(LIVE_INTERVAL_MIN_S, Math.min(LIVE_INTERVAL_MAX_S, raw));
            secInput.value = String(v);
            entry.intervalMs = v * 1000;
            void patchLiveInterval(id, v);
        }
    });
    const unit = document.createElement("span");
    unit.className = "graph-card-live-interval-unit";
    unit.textContent = "s";
    intWrap.appendChild(secInput);
    intWrap.appendChild(unit);
    entry.intervalInput = secInput;
    entry.intervalWrap = intWrap;

    wrap.appendChild(btn);
    wrap.appendChild(refreshBtn);
    entry.btn = btn;
    sessionEntries.set(id, entry);
    return wrap;
}

// ── Session graphs SSE stream ────────────────────────────────────────────────
// Single EventSource connection that streams live updates for ALL session
// graphs.  The server materializes, diffs by signature, and pushes only
// changed graphs.  The frontend re-renders only cards in the live set.

export function startSessionLiveStream(): void {
    if (sessionEventSource) return;
    sessionEventSource = new EventSource("/api/graphs/session/live");
    sessionEventSource.onmessage = (ev: MessageEvent) => {
        try {
            const msg = JSON.parse(ev.data);
            if (msg.type === "graph_update") reRenderSessionGraph(msg as ChartConfig);
        } catch { /* ignore malformed frames */ }
    };
    sessionEventSource.onerror = () => {
        // EventSource auto-reconnects; leave cards showing last-known data.
    };
}

export function closeSessionLiveStream(): void {
    if (sessionEventSource) {
        sessionEventSource.close();
        sessionEventSource = null;
    }
    liveGraphIds.clear();
    sessionEntries.clear();
}

// ── Card lifecycle ───────────────────────────────────────────────────────────

export interface RenderGraphsOptions {
    deletable?: boolean;
    onDeleted?: () => void;
}

export function createGraphCard(
    g: ChartConfig,
    container: HTMLElement,
    opts?: RenderGraphsOptions,
): { card: HTMLElement; chart: ChartInstance } {
    const card = document.createElement("div");
    card.className = "graph-card";
    const titleRow = document.createElement("div");
    titleRow.className = "graph-card-title-row";
    const titleEl = document.createElement("div");
    titleEl.className = "graph-card-title";
    titleEl.textContent = g.title || g.chart_type + " chart";
    titleRow.appendChild(titleEl);
    card.appendChild(titleRow);

    const canvas = document.createElement("canvas");
    card.appendChild(canvas);
    const caption = buildGraphSourceCaption(g);
    if (caption) card.appendChild(caption);
    container.appendChild(card);

    let liveEntry: LiveGraphEntry | null = null;
    if (g.can_live && g.graph_id != null) {
        liveEntry = {
            card,
            titleEl,
            canvas,
            chart: { destroy() {} },
            btn: null as unknown as HTMLButtonElement,
            descEl: caption
                ? caption.querySelector<HTMLElement>(".graph-card-source-snippet")
                : null,
            intervalMs: 15000,
            chartsArr: panelFor(container).charts,
        };
    }

    let chart: ChartInstance = { destroy() {} };
    // A materialization failure (or an unconfigured graph) renders a message
    // block over the canvas area, mirroring the pinned graphs' error state —
    // the title and source caption stay so the card never blanks completely.
    if (g.state === "error" || g.state === "not configured") {
        const err = document.createElement("div");
        err.className = "graph-card-error";
        err.textContent = /connect|disconnected/i.test(g.message || "")
            ? "Database not connected — check connection settings in Admin \u2192 Tents."
            : (g.message || (g.state === "error" ? "Could not load this graph." : "Not configured — set it up in Admin Settings."));
        card.insertBefore(err, canvas);
        canvas.style.display = "none";
    } else {
        try {
            chart = new Chart(canvas, buildChartJsConfig(g));
            panelFor(container).charts.push(chart);
        } catch {
            const err = document.createElement("div");
            err.className = "graph-card-error";
            err.textContent = "Could not render this graph.";
            card.appendChild(err);
        }
    }
    if (liveEntry) liveEntry.chart = chart;

    if (opts?.deletable !== false) {
        const delBtn = document.createElement("button");
        delBtn.className = "graph-card-delete";
        delBtn.type = "button";
        delBtn.title = "Delete this graph";
        delBtn.textContent = "\u00d7";
        const controlsRow = document.createElement("div");
        controlsRow.className = "graph-card-controls";
        if (liveEntry) {
            const toggle = buildLiveToggle(g, liveEntry);
            if (toggle) controlsRow.appendChild(toggle);
        }
        controlsRow.appendChild(delBtn);
        if (liveEntry?.intervalWrap) controlsRow.appendChild(liveEntry.intervalWrap);
        card.insertBefore(controlsRow, titleRow);
        delBtn.addEventListener("click", () => deleteGraphCard(g, card, chart, container, opts));
    }

    applyPlanBlockOverlay(card, g.plan_notice);

    return { card, chart };
}

let _disconnectCount = 0;
let _onDisconnectChange: ((count: number) => void) | null = null;
export function getDisconnectCount(): number { return _disconnectCount; }
export function setDisconnectCount(n: number): void { _disconnectCount = n; }
export function onDisconnectChange(cb: (count: number) => void): void { _onDisconnectChange = cb; }

export function renderGraphs(
    graphs: ChartConfig[],
    container: HTMLElement,
    opts?: RenderGraphsOptions,
): number {
    if (!graphs || graphs.length === 0) { _disconnectCount = 0; return 0; }
    let errors = 0;
    for (const g of graphs) {
        if (g.state === "error" || g.state === "not configured") {
            errors++;
            continue;
        }
        createGraphCard(g, container, opts);
    }
    _disconnectCount = errors;
    return errors;
}

export function countGraphs(container: HTMLElement | null): number {
    return container ? container.querySelectorAll(".graph-card").length : 0;
}

export function clearGraphs(container: HTMLElement): void {
    const p = panelFor(container);
    for (const c of p.charts) {
        try { c.destroy(); } catch { /* already destroyed */ }
    }
    p.charts = [];
    // Remove only the graph cards — never the container's empty-state element
    // ("No graphs yet") — so the empty state can be shown again later.
    container.querySelectorAll(".graph-card").forEach((card) => card.remove());
}

export function deleteGraphCard(
    g: ChartConfig,
    card: HTMLElement,
    chart: ChartInstance,
    container: HTMLElement,
    opts?: RenderGraphsOptions,
): void {
    if (g.graph_id != null) stopLiveGraph(String(g.graph_id));
    confirmDoubleAction("Delete this graph? This cannot be undone.", async () => {
        try {
            let graphId = g.graph_id;
            if (!graphId) {
                const data = await fetchJSON<{ data: { graphs: ChartConfig[] } }>("/api/graphs/session", { toastErrors: false });
                const saved = data?.data?.graphs || [];
                const signature = graphSignature(g);
                let match = saved.find((s) => s.graph_id && graphSignature(s) === signature);
                if (!match) match = saved.find((s) => s.title === g.title && s.chart_type === g.chart_type);
                graphId = match?.graph_id;
                if (graphId) g.graph_id = graphId;
            }
            if (graphId) {
                const res = await fetch(`/api/graphs/${graphId}`, { method: "DELETE", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } });
                if (!(window as any).requireAuth(res)) return;
                if (!res.ok) return;
            }
            try { chart.destroy(); } catch { /* already destroyed */ }
            const p = panelFor(container);
            p.charts = p.charts.filter((c) => c !== chart);
            card.remove();
            opts?.onDeleted?.();
        } catch { /* ignore */ }
    }, "Delete", false);
}

// ── Saved (agent-generated) graphs ──────────────────────────────────────────

export async function fetchSavedGraphCount(): Promise<number> {
    try {
        const data = await fetchJSON<{ data: { graphs: ChartConfig[] } }>("/api/graphs/session", { toastErrors: false });
        return data?.data?.graphs?.length ?? 0;
    } catch {
        return 0;
    }
}

export async function loadSavedGraphs(
    container: HTMLElement,
    opts?: RenderGraphsOptions,
): Promise<number> {
    try {
        const data = await fetchJSON<{ data: { graphs: ChartConfig[] } }>("/api/graphs/session", { toastErrors: false });
        const graphs = data?.data?.graphs || [];
        clearGraphs(container);
        if (graphs.length > 0) renderGraphs(graphs, container, opts);
        else _disconnectCount = 0;
        return graphs.length;
    } catch {
        _disconnectCount = 0;
        return 0;
    }
}

// ── Pinned (company) graphs ──────────────────────────────────────────────────

interface PinnedEntry {
    card: HTMLElement;
    titleEl: HTMLElement;
    bodyEl: HTMLElement;
    chart: ChartInstance | null;
    sig: string;
}

const PINNED_IDS = ["pinned-1", "pinned-2"];
const pinnedEntries = new Map<string, PinnedEntry>();
let pinnedContainer: HTMLElement | null = null;
let pinnedEventSource: EventSource | null = null;

function createPinnedCard(id: string): PinnedEntry {
    const card = document.createElement("div");
    card.className = "graph-card pinned-graph-card";
    card.dataset.pinnedId = id;

    const titleRow = document.createElement("div");
    titleRow.className = "graph-card-title-row";
    const titleEl = document.createElement("div");
    titleEl.className = "graph-card-title";
    titleEl.textContent = "Loading...";
    titleRow.appendChild(titleEl);
    card.appendChild(titleRow);

    const bodyEl = document.createElement("div");
    bodyEl.className = "pinned-graph-body";
    bodyEl.textContent = "Loading...";
    card.appendChild(bodyEl);

    if (pinnedContainer) pinnedContainer.appendChild(card);

    const entry: PinnedEntry = { card, titleEl, bodyEl, chart: null, sig: "" };
    pinnedEntries.set(id, entry);
    return entry;
}

function destroyPinnedChart(entry: PinnedEntry): void {
    if (entry.chart) {
        try { entry.chart.destroy(); } catch { /* already destroyed */ }
        entry.chart = null;
    }
}

function showPinnedState(entry: PinnedEntry, kind: "error" | "not configured", msg: string): void {
    entry.bodyEl.innerHTML = "";
    const status = document.createElement("div");
    status.className = "pinned-graph-status";
    status.textContent = msg;
    entry.bodyEl.appendChild(status);
    entry.card.classList.toggle("pinned-state-error", kind === "error");
    entry.card.classList.toggle("pinned-state-empty", kind === "not configured");
}

function applyPinnedUpdate(g: PinnedGraph): void {
    if (!pinnedContainer) return;
    const id = String(g.graph_id || "");
    let entry = pinnedEntries.get(id);
    if (!entry) entry = createPinnedCard(id);

    // The overlay depends only on the plan-limit state, not the chart content,
    // so it must refresh even when the same chart is pushed again (e.g. the
    // SSE stream delivers a "notice changed" frame with identical signatures).
    applyPlanBlockOverlay(entry.card, g.plan_notice);

    // Same rendered content as the last push (REST load and the SSE stream can
    // both deliver the identical graph on page load) → skip the destroy/rebuild.
    const sig = graphSignature(g);
    if (entry.sig === sig) return;
    entry.sig = sig;

    entry.titleEl.textContent = g.title || g.chart_type + " chart";
    destroyPinnedChart(entry);
    entry.bodyEl.innerHTML = "";
    entry.card.classList.remove("pinned-state-error", "pinned-state-empty");

    if (g.state === "ok") {
        const canvas = document.createElement("canvas");
        entry.bodyEl.appendChild(canvas);
        try {
            entry.chart = new Chart(canvas, buildChartJsConfig(g));
        } catch {
            showPinnedState(entry, "error", "Could not render this graph.");
            return;
        }
        const caption = buildGraphSourceCaption(g);
        if (caption) entry.bodyEl.appendChild(caption);
    } else if (g.state === "not configured") {
        showPinnedState(entry, "not configured", g.message || "Not configured — set it up in Admin Settings.");
    } else {
        const friendlyMsg = /connect/i.test(g.message || "")
            ? "Database not connected — check connection settings in Admin \u2192 Tents."
            : (g.message || "Could not load this graph.");
        showPinnedState(entry, "error", friendlyMsg);
        const caption = buildGraphSourceCaption(g);
        if (caption) entry.bodyEl.appendChild(caption);
    }
}

export async function loadPinnedGraphs(container: HTMLElement): Promise<void> {
    pinnedContainer = container;
    container.innerHTML = "";
    for (const [id, entry] of pinnedEntries) destroyPinnedChart(entry);
    pinnedEntries.clear();
    for (const id of PINNED_IDS) createPinnedCard(id);

    try {
        const data = await fetchJSON<{ data: { graphs: PinnedGraph[] } }>("/api/graphs/pinned", { toastErrors: false });
        const graphs = data?.data?.graphs || [];
        for (const g of graphs) applyPinnedUpdate(g);
    } catch {
        for (const id of PINNED_IDS) {
            const entry = pinnedEntries.get(id);
            if (entry) showPinnedState(entry, "error", "Could not load pinned graphs.");
        }
    }
}

export function startPinnedLiveStream(container: HTMLElement): void {
    pinnedContainer = container;
    if (pinnedEventSource) return;
    pinnedEventSource = new EventSource("/api/graphs/live");
    pinnedEventSource.onmessage = (ev: MessageEvent) => {
        try {
            const msg = JSON.parse(ev.data);
            if (msg.type === "graph_update") applyPinnedUpdate(msg as PinnedGraph);
        } catch { /* ignore malformed frames */ }
    };
    pinnedEventSource.onerror = () => {
        // EventSource auto-reconnects; leave cards showing last-known data.
    };
}

export function closePinnedLiveStream(): void {
    if (pinnedEventSource) {
        pinnedEventSource.close();
        pinnedEventSource = null;
    }
    for (const entry of pinnedEntries.values()) destroyPinnedChart(entry);
}
