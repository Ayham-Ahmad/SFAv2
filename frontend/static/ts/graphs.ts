import { confirmDoubleAction, fetchJSON, getCsrfToken } from "./base.js";
import type { ChartConfig, ChartInstance, PinnedGraph } from "./types.js";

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

function cssVar(name: string): string {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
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

export function formatChartValue(value: unknown, format: string | undefined): string {
    if (!format || format === "text") return String(value ?? "");
    if (typeof value === "object") return String(value ?? "");
    const num = Number(value);
    const isNum = Number.isFinite(num);
    switch (format) {
        case "number":
            return isNum ? num.toLocaleString("en-US", { maximumFractionDigits: 1 }) : String(value);
        case "compact":
            return isNum
                ? new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(num)
                : String(value);
        case "currency":
            return isNum
                ? new Intl.NumberFormat("en-US", {
                      style: "currency", currency: "USD",
                      notation: "compact", maximumFractionDigits: 1,
                  }).format(num)
                : String(value);
        case "percent":
            // Percent data is a fraction (0.64) → "64%".
            return isNum
                ? new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 1 }).format(num)
                : String(value);
        case "date": {
            const d = parseDateValue(value);
            return d ? d.toLocaleDateString("en-US", { year: "numeric", month: "short" }) : String(value);
        }
        default:
            return String(value);
    }
}

function tickFormatCallback(format: string | undefined): ((v: unknown) => string) | undefined {
    if (!format) return undefined;
    return (v: unknown) => formatChartValue(v, format);
}

// Category-axis tick label. Chart.js passes the tick INDEX (not the label) to
// category-axis callbacks, so we resolve the label from the axis's own label
// array. Applies the "every N points" skip, then the value format if any.
// Blank labels (e.g. x2 labels blanked server-side) render as empty space.
function axisTickCallback(
    format: string | undefined,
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
    if (chartType === "polararea") chartType = "polarArea";

    const colors = ["#ffc107", "#198754", "#0d6efd", "#dc3545", "#6f42c1", "#fd7e14", "#20c997", "#d63384"];
    const isSingle = datasets.length <= 1;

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
        } else if (chartType === "pie" || chartType === "doughnut" || chartType === "polarArea") {
            d.backgroundColor = labels.map((_, j) => colors[j % colors.length]);
            d.borderColor = baseColor;
            d.borderWidth = 2;
    } else if (chartType === "radar" || chartType === "polarArea") {
            d.backgroundColor = `rgba(${accentRgb}, 0.15)`;
            d.borderColor = ci;
            d.pointBackgroundColor = ci;
            d.borderWidth = 2;
        } else if (chartType === "scatter") {
            d.backgroundColor = accentColor;
            d.pointRadius = 4;
            d.borderColor = accentColor;
        }

        return d;
    });

    const config: Record<string, any> = {
        type: chartType,
        data: { labels: chartType === "scatter" ? [] : labels, datasets: chartDatasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: {
                    display: chartType === "pie" || chartType === "doughnut" ||
                        chartType === "polarArea" || chartType === "radar" || datasets.length > 1,
                    labels: { color: textColor, font: { family: "monospace", size: 11 } },
                },
            },
        },
    };

    // Per-axis value formats (currency/percent/date/...) driving tick labels.
    const formats = (opts.formats || {}) as Record<string, string | undefined>;
    const everyN = Number(opts.x_every_n) || 0;
    const isAxesChart = chartType !== "pie" && chartType !== "doughnut" &&
        chartType !== "polarArea" && chartType !== "radar" && chartType !== "scatter";

    if (isAxesChart) {
        config.options.scales = {
            x: {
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
    } else if (chartType === "scatter") {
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
    } else if (chartType === "radar") {
        config.options.scales = {
            r: {
                ticks: { color: textColor, font: { family: "monospace", size: 10 }, backdropColor: "transparent" },
                grid: { color: gridColor },
                pointLabels: { color: textColor, font: { family: "monospace", size: 11 } },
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
        let fmt: string | undefined;
        if (ds.yAxisID === "y2") fmt = formats.y2;
        else if (ds.yAxisID === "y" || !ds.yAxisID) fmt = formats.y;
        let raw = ctx?.raw;
        if (raw && typeof raw === "object") raw = (raw as { y?: unknown }).y ?? raw;
        const label = ds.label ? String(ds.label) + ": " : "";
        return label + formatChartValue(raw, fmt);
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

    return config;
}

export function buildGraphSourceCaption(g: ChartConfig): HTMLElement | null {
    const prov = g.provenance || {};

    const cap = document.createElement("div");
    cap.className = "graph-card-source";

    const parts: string[] = [];
    if (prov.tables?.length) parts.push(prov.tables.join(", "));
    if (prov.columns?.length) parts.push(prov.columns.join(", "));

    if (parts.length) {
        const line1 = document.createElement("div");
        line1.textContent = "Source: " + parts.join(" · ");
        cap.appendChild(line1);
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

export function graphSignature(g: ChartConfig): string {
    const labels = g.labels || [];
    const dss = (g.datasets || []).map((d) => `${d.label || ""}:${(d.values || []).length}`).join("|");
    return [g.title || "", g.chart_type, (g.description || "").slice(0, 80), labels.length, dss].join("::");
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

    const chart = new Chart(canvas, buildChartJsConfig(g));
    panelFor(container).charts.push(chart);

    if (opts?.deletable !== false) {
        const delBtn = document.createElement("button");
        delBtn.className = "graph-card-delete";
        delBtn.type = "button";
        delBtn.title = "Delete this graph";
        delBtn.textContent = "\u00d7";
        titleRow.insertBefore(delBtn, titleRow.firstChild);
        delBtn.addEventListener("click", () => deleteGraphCard(g, card, chart, container, opts));
    }

    return { card, chart };
}

export function renderGraphs(
    graphs: ChartConfig[],
    container: HTMLElement,
    opts?: RenderGraphsOptions,
): void {
    if (!graphs || graphs.length === 0) return;
    for (const g of graphs) createGraphCard(g, container, opts);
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
    container.innerHTML = "";
}

export function deleteGraphCard(
    g: ChartConfig,
    card: HTMLElement,
    chart: ChartInstance,
    container: HTMLElement,
    opts?: RenderGraphsOptions,
): void {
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
        return graphs.length;
    } catch {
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
        showPinnedState(entry, "error", g.message || "Could not load this graph.");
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
