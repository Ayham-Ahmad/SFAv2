import { showToast, fetchJSON, escapeHtml } from "./base.js";

declare const Chart: any;

interface UsageTotals {
    input_cache_hit: number;
    input_cache_miss: number;
    output: number;
    cost: number;
    calls: number;
}

interface UsageRow {
    date: string;
    model: string;
    provider: string;
    input_cache_hit: number;
    input_cache_miss: number;
    output: number;
    cost: number;
    calls: number;
}

interface UsageDaily {
    date: string;
    input_cache_hit: number;
    input_cache_miss: number;
    output: number;
    cost: number;
    calls: number;
}

interface UsageByModel {
    model: string;
    provider: string;
    input_cache_hit: number;
    input_cache_miss: number;
    output: number;
    tokens: number;
    cost: number;
    calls: number;
    feedback: number;
    avg_response_time: number;
    avg_memory_usage: number;
}

interface UsagePayload {
    totals: UsageTotals;
    daily: UsageDaily[];
    rows: UsageRow[];
    by_model: UsageByModel[];
}

const kpiCacheHit = document.querySelector<HTMLDivElement>("#kpi_cache_hit");
const kpiCacheMiss = document.querySelector<HTMLDivElement>("#kpi_cache_miss");
const kpiOutput = document.querySelector<HTMLDivElement>("#kpi_output");
const kpiCost = document.querySelector<HTMLDivElement>("#kpi_cost");
const kpiCalls = document.querySelector<HTMLDivElement>("#kpi_calls");
const fromInput = document.querySelector<HTMLInputElement>("#filter_from");
const toInput = document.querySelector<HTMLInputElement>("#filter_to");
const tableBody = document.querySelector<HTMLTableSectionElement>("#usage_table_body");
const chartCanvas = document.querySelector<HTMLCanvasElement>("#usage_chart");
const pill = document.querySelector<HTMLButtonElement>("#usage_time_pill");
const dropdown = document.querySelector<HTMLElement>("#usage_time_dropdown");
const menuEl = document.querySelector<HTMLElement>("#usage_time_menu");
const timeValue = document.querySelector<HTMLElement>("#usage_time_value");
const customFields = document.querySelector<HTMLElement>("#usage_custom_fields");

const PRESET_LABELS: Record<string, string> = {
    "7": "Last 7 days",
    "30": "Last 30 days",
    "90": "Last 90 days",
    all: "All time",
    custom: "Custom range",
};

let chart: any = null;
let activePreset: string = "all";

init();

function init(): void {
    if (!tableBody) return;
    pill?.addEventListener("click", (e) => {
        e.stopPropagation();
        toggleMenu();
    });
    customFields?.addEventListener("click", (e) => e.stopPropagation());
    menuEl?.addEventListener("click", (e) => e.stopPropagation());
    document.addEventListener("click", closeMenu);
    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") closeMenu();
    });
    document.querySelectorAll<HTMLButtonElement>(".usage-time-option").forEach((btn) => {
        btn.addEventListener("click", () => applyPreset(btn.dataset.preset ?? "all"));
    });
    fromInput?.addEventListener("change", () => {
        activePreset = "custom";
        normalizeRange();
        syncMenu();
        loadUsage();
        maybeCloseAfterRange();
    });
    toInput?.addEventListener("change", () => {
        activePreset = "custom";
        normalizeRange();
        syncMenu();
        loadUsage();
        maybeCloseAfterRange();
    });
    syncMenu();
    loadUsage();
}

function toggleMenu(): void {
    const open = dropdown?.classList.toggle("open") ?? false;
    if (pill) pill.setAttribute("aria-expanded", String(open));
}

function closeMenu(): void {
    dropdown?.classList.remove("open");
    if (pill) pill.setAttribute("aria-expanded", "false");
}

function applyPreset(preset: string): void {
    activePreset = preset;
    if (preset === "all") {
        if (fromInput) fromInput.value = "";
        if (toInput) toInput.value = "";
    } else if (preset !== "custom") {
        const days = Number(preset);
        const to = new Date();
        const from = new Date();
        from.setDate(from.getDate() - (days - 1));
        if (fromInput) fromInput.value = toDateString(from);
        if (toInput) toInput.value = toDateString(to);
    } else {
        if (fromInput && toInput && !fromInput.value && !toInput.value) {
            const to = new Date();
            const from = new Date();
            from.setDate(from.getDate() - 29);
            fromInput.value = toDateString(from);
            toInput.value = toDateString(to);
        }
    }
    syncMenu();
    if (preset !== "custom") closeMenu();
    loadUsage();
}

function normalizeRange(): void {
    if (!fromInput || !toInput) return;
    if (fromInput.value && toInput.value && fromInput.value > toInput.value) {
        const tmp = fromInput.value;
        fromInput.value = toInput.value;
        toInput.value = tmp;
    }
}

function maybeCloseAfterRange(): void {
    if (fromInput?.value && toInput?.value) closeMenu();
}

function syncMenu(): void {
    if (timeValue) timeValue.textContent = PRESET_LABELS[activePreset] ?? "All time";
    document.querySelectorAll<HTMLButtonElement>(".usage-time-option").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.preset === activePreset);
    });
    if (customFields) customFields.classList.toggle("open", activePreset === "custom");
}

function toDateString(date: Date): string {
    const y = date.getFullYear();
    const m = String(date.getMonth() + 1).padStart(2, "0");
    const d = String(date.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
}

async function loadUsage(): Promise<void> {
    if (!tableBody) return;
    tableBody.innerHTML = "<tr><td colspan='10'>Loading...</td></tr>";
    const params = new URLSearchParams();
    if (fromInput?.value) params.set("from", fromInput.value);
    if (toInput?.value) params.set("to", toInput.value);
    const qs = params.toString();
    const url = qs ? `/api/super-admin/usage/llm?${qs}` : "/api/super-admin/usage/llm";
    try {
        const data = await fetchJSON<UsagePayload>(url, { toastErrors: false });
        renderKpis(data.totals);
        renderChart(data.daily || []);
        renderTable(data.by_model || []);
    } catch (e) {
        tableBody.innerHTML =
            "<tr><td colspan='10'>Failed to load usage data.</td></tr>";
        showToast((e as Error).message, "error");
    }
}

function renderKpis(totals: UsageTotals | undefined): void {
    if (!totals) return;
    if (kpiCacheHit) kpiCacheHit.textContent = formatInt(totals.input_cache_hit);
    if (kpiCacheMiss) kpiCacheMiss.textContent = formatInt(totals.input_cache_miss);
    if (kpiOutput) kpiOutput.textContent = formatInt(totals.output);
    if (kpiCost) kpiCost.textContent = formatMoney(totals.cost);
    if (kpiCalls) kpiCalls.textContent = formatInt(totals.calls);
}

function renderChart(daily: UsageDaily[]): void {
    if (!chartCanvas || typeof Chart === "undefined") return;
    if (chart) {
        chart.destroy();
        chart = null;
    }
    const cacheHit = cssVar("--positive", "#6B8F71");
    const cacheMiss = cssVar("--accent-primary", "#A08A81");
    const output = cssVar("--negative", "#C98072");
    chart = new Chart(chartCanvas.getContext("2d"), {
        type: "line",
        data: {
            labels: daily.map((d) => d.date),
            datasets: [
                {
                    label: "Input (Cache hit)",
                    data: daily.map((d) => d.input_cache_hit),
                    borderColor: cacheHit,
                    backgroundColor: hexToRgba(cacheHit, 0.25),
                    fill: true,
                    tension: 0.3,
                    pointRadius: 0,
                },
                {
                    label: "Input (Cache miss)",
                    data: daily.map((d) => d.input_cache_miss),
                    borderColor: cacheMiss,
                    backgroundColor: hexToRgba(cacheMiss, 0.25),
                    fill: true,
                    tension: 0.3,
                    pointRadius: 0,
                },
                {
                    label: "Output",
                    data: daily.map((d) => d.output),
                    borderColor: output,
                    backgroundColor: hexToRgba(output, 0.25),
                    fill: true,
                    tension: 0.3,
                    pointRadius: 0,
                },
            ],
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            scales: {
                x: {
                    grid: { display: false },
                    ticks: { maxTicksLimit: 10, color: cssVar("--text-dim", "#999999") },
                },
                y: {
                    beginAtZero: true,
                    ticks: {
                        color: cssVar("--text-dim", "#999999"),
                        callback: (value: number) => compactNumber(value),
                    },
                },
            },
            plugins: {
                legend: {
                    labels: { color: cssVar("--text-muted", "#aaaaaa") },
                },
            },
        },
    });
}

function renderTable(byModel: UsageByModel[]): void {
    if (!tableBody) return;
    tableBody.innerHTML = "";
    if (byModel.length === 0) {
        tableBody.innerHTML =
            "<tr><td colspan='10'>No usage data in this range.</td></tr>";
        return;
    }
    for (const m of byModel) {
        const tr = document.createElement("tr");
        tr.innerHTML = `
      <td>${escapeHtml(m.model)}</td>
      <td class="num">${formatNumber(m.input_cache_hit)}</td>
      <td class="num">${formatNumber(m.input_cache_miss)}</td>
      <td class="num">${formatNumber(m.output)}</td>
      <td class="num">${formatNumber(m.tokens)}</td>
      <td class="num">$${m.cost.toFixed(2)}</td>
      <td class="num">${formatNumber(m.calls)}</td>
      <td>${renderFeedback(m.feedback)}</td>
      <td>${m.avg_response_time.toFixed(2)}<span class="metric-unit">s</span></td>
      <td>${m.avg_memory_usage.toFixed(1)}<span class="metric-unit">MB</span></td>
    `;
        tableBody.appendChild(tr);
    }
}

function formatNumber(n: number): string {
    const value = Number(n || 0);
    if (value >= 1_000_000) return (value / 1_000_000).toFixed(1) + "M";
    if (value >= 1_000) return (value / 1_000).toFixed(1) + "K";
    return String(value);
}

function renderFeedback(pct: number): string {
    const clamped = Math.max(0, Math.min(100, pct));
    let cls = "neutral";
    if (clamped >= 50) cls = "positive";
    else if (clamped > 0) cls = "negative";

    return `
    <div class="feedback-bar-wrapper">
      <div class="feedback-bar-graph">
        <div class="feedback-bar-graph-fill ${cls}" style="width: ${clamped}%"></div>
      </div>
      <span class="feedback-value">${clamped.toFixed(0)}%</span>
    </div>
  `;
}

function cssVar(name: string, fallback: string): string {
    const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return value || fallback;
}

function hexToRgba(color: string, alpha: number): string {
    const match = color.match(/^#([0-9a-f]{6})$/i);
    if (match) {
        const n = parseInt(match[1], 16);
        return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
    }
    return color;
}

function formatInt(n: number): string {
    return Number(n || 0).toLocaleString("en-US");
}

function formatMoney(cost: number): string {
    const value = Number(cost || 0);
    if (value === 0) return "$0.00";
    return `$${value.toLocaleString("en-US", { maximumFractionDigits: 4 })}`;
}

function compactNumber(n: number): string {
    if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + "M";
    if (n >= 1_000) return (n / 1_000).toFixed(1) + "K";
    return String(n);
}
