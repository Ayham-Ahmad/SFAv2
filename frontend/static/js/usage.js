import { showToast, fetchJSON, escapeHtml } from "./base.js";
const kpiCacheHit = document.querySelector("#kpi_cache_hit");
const kpiCacheMiss = document.querySelector("#kpi_cache_miss");
const kpiOutput = document.querySelector("#kpi_output");
const kpiCost = document.querySelector("#kpi_cost");
const kpiCalls = document.querySelector("#kpi_calls");
const fromInput = document.querySelector("#filter_from");
const toInput = document.querySelector("#filter_to");
const tableBody = document.querySelector("#usage_table_body");
const chartCanvas = document.querySelector("#usage_chart");
const pill = document.querySelector("#usage_time_pill");
const dropdown = document.querySelector("#usage_time_dropdown");
const menuEl = document.querySelector("#usage_time_menu");
const timeValue = document.querySelector("#usage_time_value");
const customFields = document.querySelector("#usage_custom_fields");
const PRESET_LABELS = {
    "7": "Last 7 days",
    "30": "Last 30 days",
    "90": "Last 90 days",
    all: "All time",
    custom: "Custom range",
};
let chart = null;
let activePreset = "all";
init();
function init() {
    if (!tableBody)
        return;
    pill?.addEventListener("click", (e) => {
        e.stopPropagation();
        toggleMenu();
    });
    customFields?.addEventListener("click", (e) => e.stopPropagation());
    menuEl?.addEventListener("click", (e) => e.stopPropagation());
    document.addEventListener("click", closeMenu);
    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape")
            closeMenu();
    });
    document.querySelectorAll(".usage-time-option").forEach((btn) => {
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
function toggleMenu() {
    const open = dropdown?.classList.toggle("open") ?? false;
    if (pill)
        pill.setAttribute("aria-expanded", String(open));
}
function closeMenu() {
    dropdown?.classList.remove("open");
    if (pill)
        pill.setAttribute("aria-expanded", "false");
}
function applyPreset(preset) {
    activePreset = preset;
    if (preset === "all") {
        if (fromInput)
            fromInput.value = "";
        if (toInput)
            toInput.value = "";
    }
    else if (preset !== "custom") {
        const days = Number(preset);
        const to = new Date();
        const from = new Date();
        from.setDate(from.getDate() - (days - 1));
        if (fromInput)
            fromInput.value = toDateString(from);
        if (toInput)
            toInput.value = toDateString(to);
    }
    else {
        if (fromInput && toInput && !fromInput.value && !toInput.value) {
            const to = new Date();
            const from = new Date();
            from.setDate(from.getDate() - 29);
            fromInput.value = toDateString(from);
            toInput.value = toDateString(to);
        }
    }
    syncMenu();
    if (preset !== "custom")
        closeMenu();
    loadUsage();
}
function normalizeRange() {
    if (!fromInput || !toInput)
        return;
    if (fromInput.value && toInput.value && fromInput.value > toInput.value) {
        const tmp = fromInput.value;
        fromInput.value = toInput.value;
        toInput.value = tmp;
    }
}
function maybeCloseAfterRange() {
    if (fromInput?.value && toInput?.value)
        closeMenu();
}
function syncMenu() {
    if (timeValue)
        timeValue.textContent = PRESET_LABELS[activePreset] ?? "All time";
    document.querySelectorAll(".usage-time-option").forEach((btn) => {
        btn.classList.toggle("active", btn.dataset.preset === activePreset);
    });
    if (customFields)
        customFields.classList.toggle("open", activePreset === "custom");
}
function toDateString(date) {
    const y = date.getFullYear();
    const m = String(date.getMonth() + 1).padStart(2, "0");
    const d = String(date.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
}
async function loadUsage() {
    if (!tableBody)
        return;
    tableBody.innerHTML = "<tr><td colspan='10'>Loading...</td></tr>";
    const params = new URLSearchParams();
    if (fromInput?.value)
        params.set("from", fromInput.value);
    if (toInput?.value)
        params.set("to", toInput.value);
    const qs = params.toString();
    const url = qs ? `/api/super-admin/usage/llm?${qs}` : "/api/super-admin/usage/llm";
    try {
        const data = await fetchJSON(url, { toastErrors: false });
        renderKpis(data.totals);
        renderChart(data.daily || []);
        renderTable(data.by_model || []);
    }
    catch (e) {
        tableBody.innerHTML =
            "<tr><td colspan='10'>Failed to load usage data.</td></tr>";
        showToast(e.message, "error");
    }
}
function renderKpis(totals) {
    if (!totals)
        return;
    if (kpiCacheHit)
        kpiCacheHit.textContent = formatInt(totals.input_cache_hit);
    if (kpiCacheMiss)
        kpiCacheMiss.textContent = formatInt(totals.input_cache_miss);
    if (kpiOutput)
        kpiOutput.textContent = formatInt(totals.output);
    if (kpiCost)
        kpiCost.textContent = formatMoney(totals.cost);
    if (kpiCalls)
        kpiCalls.textContent = formatInt(totals.calls);
}
function renderChart(daily) {
    if (!chartCanvas || typeof Chart === "undefined")
        return;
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
                        callback: (value) => compactNumber(value),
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
function renderTable(byModel) {
    if (!tableBody)
        return;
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
function formatNumber(n) {
    const value = Number(n || 0);
    if (value >= 1_000_000)
        return (value / 1_000_000).toFixed(1) + "M";
    if (value >= 1_000)
        return (value / 1_000).toFixed(1) + "K";
    return String(value);
}
function renderFeedback(pct) {
    const clamped = Math.max(0, Math.min(100, pct));
    let cls = "neutral";
    if (clamped >= 50)
        cls = "positive";
    else if (clamped > 0)
        cls = "negative";
    return `
    <div class="feedback-bar-wrapper">
      <div class="feedback-bar-graph">
        <div class="feedback-bar-graph-fill ${cls}" style="width: ${clamped}%"></div>
      </div>
      <span class="feedback-value">${clamped.toFixed(0)}%</span>
    </div>
  `;
}
function cssVar(name, fallback) {
    const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return value || fallback;
}
function hexToRgba(color, alpha) {
    const match = color.match(/^#([0-9a-f]{6})$/i);
    if (match) {
        const n = parseInt(match[1], 16);
        return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
    }
    return color;
}
function formatInt(n) {
    return Number(n || 0).toLocaleString("en-US");
}
function formatMoney(cost) {
    const value = Number(cost || 0);
    if (value === 0)
        return "$0.00";
    return `$${value.toLocaleString("en-US", { maximumFractionDigits: 4 })}`;
}
function compactNumber(n) {
    if (n >= 1_000_000)
        return (n / 1_000_000).toFixed(1) + "M";
    if (n >= 1_000)
        return (n / 1_000).toFixed(1) + "K";
    return String(n);
}
