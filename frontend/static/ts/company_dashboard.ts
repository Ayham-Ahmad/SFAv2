import { showToast, confirmDoubleAction, fetchJSON, getCsrfToken } from "./base.js";
import {
    countGraphs,
    loadPinnedGraphs,
    loadSavedGraphs,
    startPinnedLiveStream,
    closePinnedLiveStream,
    startSessionLiveStream,
    closeSessionLiveStream,
    refreshAllGraphs,
    liveAllGraphs,
    setChartTextMinMode,
    getDisconnectCount,
    onDisconnectChange,
} from "./graphs.js";

function refreshGraphsCount(): void {
    const container = document.getElementById("graphs_container");
    const count = document.getElementById("graphs_count");
    const empty = document.getElementById("graphs_empty");
    const n = countGraphs(container);
    if (count) count.textContent = n > 0 ? `${n} chart${n > 1 ? "s" : ""}` : "";
    if (empty) empty.style.display = n > 0 ? "none" : "flex";
    syncBatchBtnVisibility();
    refreshDisconnectBanner();
}

function refreshDisconnectBanner(): void {
    const banner = document.getElementById("dashboard_disconnect_warning");
    const text = document.getElementById("dashboard_disconnect_warning_text");
    if (!banner || !text) return;
    const n = getDisconnectCount();
    if (n > 0) {
        text.textContent = `${n} chart${n > 1 ? "s" : ""} could not render because their database is not connected.`;
        banner.hidden = false;
    } else {
        banner.hidden = true;
    }
}

const GRAPH_COLS_KEY = "sfa_graph_cols";
const GRAPH_COLS_MIN = 1;
const GRAPH_COLS_MAX = 10;
const GRAPH_COLS_CUSTOM_MIN = 5;
const GRAPH_COLS_CUSTOM_MAX = 10;

// Layout control: 1-4 graphs per row, plus a cycling "n" button for 5-10.
// Choice persists in localStorage and is applied via a CSS var on the
// container (cards reflow automatically). At 4+ columns cards go square
// (dense mode); at 6+ all text is stripped — card title/source (CSS) and
// canvas text like axis ticks/legend (Chart.js options).
function setupGraphColumnSwitch(): void {
    const container = document.getElementById("graphs_container");
    const buttons = Array.from(document.querySelectorAll<HTMLButtonElement>(".graphs-col-btn"));
    const custom = document.getElementById("graphs-col-custom") as HTMLButtonElement | null;
    if (!container || buttons.length === 0) return;

    let cols = parseInt(localStorage.getItem(GRAPH_COLS_KEY) || "1", 10);
    if (Number.isNaN(cols) || cols < GRAPH_COLS_MIN || cols > GRAPH_COLS_MAX) cols = 1;

    const apply = (n: number) => {
        container.style.setProperty("--graph-cols", String(n));
        const customActive = n >= GRAPH_COLS_CUSTOM_MIN;
        for (const b of buttons) b.classList.toggle("active", b.dataset.cols === String(n));
        if (custom) {
            custom.classList.toggle("active", customActive);
            custom.textContent = customActive ? String(n) : "n";
            custom.title = n >= GRAPH_COLS_CUSTOM_MIN
                ? `${n} per row (click to cycle 5-10)`
                : "5-10 per row (click to cycle)";
        }
        container.classList.toggle("graph-cols-dense", n >= 4);
        container.classList.toggle("graph-cols-mini", n >= 6);
        setChartTextMinMode(n >= 6);
    };
    apply(cols);

    for (const b of buttons) {
        if (b === custom) continue;
        b.addEventListener("click", () => {
            const n = parseInt(b.dataset.cols || "1", 10);
            localStorage.setItem(GRAPH_COLS_KEY, String(n));
            apply(n);
        });
    }
    if (custom) {
        custom.addEventListener("click", () => {
            const current = parseInt(localStorage.getItem(GRAPH_COLS_KEY) || "1", 10);
            const base = current >= GRAPH_COLS_CUSTOM_MIN ? current : GRAPH_COLS_CUSTOM_MAX;
            let n = base + 1;
            if (n > GRAPH_COLS_CUSTOM_MAX) n = GRAPH_COLS_CUSTOM_MIN;
            localStorage.setItem(GRAPH_COLS_KEY, String(n));
            apply(n);
        });
    }
}

function syncBatchBtnVisibility(): void {
    const count = countGraphs(document.getElementById("graphs_container"));
    for (const id of ["graphs_delete_all", "graphs_refresh_all", "graphs_live_all"]) {
        const btn = document.getElementById(id);
        if (btn) btn.classList.toggle("show", count > 0);
    }
}

function wireBatchButtons(): void {
    const refreshAllBtn = document.getElementById("graphs_refresh_all");
    if (refreshAllBtn) {
        refreshAllBtn.addEventListener("click", () => {
            if (countGraphs(document.getElementById("graphs_container")) === 0) {
                showToast("No graphs to refresh", "info");
                return;
            }
            refreshAllGraphs();
        });
    }
    const liveAllBtn = document.getElementById("graphs_live_all") as HTMLButtonElement | null;
    if (liveAllBtn) {
        liveAllBtn.addEventListener("click", () => {
            if (countGraphs(document.getElementById("graphs_container")) === 0) {
                showToast("No graphs to toggle live", "info");
                return;
            }
            const on = liveAllGraphs();
            liveAllBtn.textContent = on ? "Stop all" : "Live all";
        });
    }
}

function wireDeleteAll(): void {
    const btn = document.getElementById("graphs_delete_all") as HTMLButtonElement | null;
    if (!btn) return;
    btn.addEventListener("click", () => {
        const container = document.getElementById("graphs_container");
        if (!container || countGraphs(container) === 0) {
            showToast("No graphs to delete", "info");
            return;
        }
        confirmDoubleAction(
            "Delete ALL graphs? This cannot be undone.",
            async () => {
                try {
                    const res = await fetch("/api/graphs/delete_all_session", {
                        method: "DELETE",
                        credentials: "include",
                        headers: { "X-CSRF-Token": getCsrfToken() },
                    });
                    if (!(window as any).requireAuth(res)) return;
                    if (!res.ok) {
                        showToast("Failed to delete graphs", "error");
                        return;
                    }
                    loadSavedGraphs(container, { onDeleted: refreshGraphsCount }).then(() => refreshGraphsCount());
                    showToast("All graphs deleted", "success");
                } catch {
                    showToast("Failed to delete graphs", "error");
                }
            },
            "Delete all",
            false,
        );
    });
}

const PLAN_WARNING_DISMISS_KEY = "sfa_plan_warning_dismissed_dashboard";

function wirePlanWarningDismiss(): void {
    const banner = document.getElementById("dashboard_plan_warning");
    const closeBtn = document.getElementById("dashboard_plan_warning_close");
    if (!banner || !closeBtn) return;
    closeBtn.addEventListener("click", () => {
        banner.hidden = true;
        sessionStorage.setItem(PLAN_WARNING_DISMISS_KEY, "1");
    });
}

async function loadPlanGraceWarning(): Promise<void> {
    const banner = document.getElementById("dashboard_plan_warning");
    const text = document.getElementById("dashboard_plan_warning_text");
    if (!banner || !text) return;
    if (sessionStorage.getItem(PLAN_WARNING_DISMISS_KEY)) return;
    try {
        const status: { plan_over_limits: boolean; plan_message: string | null } = await fetchJSON<{ plan_over_limits: boolean; plan_message: string | null }>(
            "/api/chat/status",
            { toastErrors: false },
        );
        if (status.plan_over_limits && status.plan_message) {
            text.textContent = status.plan_message;
            banner.hidden = false;
        }
    } catch {
        /* non-fatal — the banner is informational only */
    }
}

async function init(): Promise<void> {
    const pinnedContainer = document.getElementById("pinned_graphs_container") as HTMLElement | null;
    const graphsContainer = document.getElementById("graphs_container");

    wirePlanWarningDismiss();
    loadPlanGraceWarning();
    onDisconnectChange(() => refreshDisconnectBanner());

    if (pinnedContainer) {
        await loadPinnedGraphs(pinnedContainer);
        startPinnedLiveStream(pinnedContainer);
    }

    if (graphsContainer) {
        await loadSavedGraphs(graphsContainer, { onDeleted: refreshGraphsCount });
        refreshGraphsCount();
        setupGraphColumnSwitch();
        wireBatchButtons();
        wireDeleteAll();
        startSessionLiveStream();
    }
}

window.addEventListener("pagehide", () => {
    closePinnedLiveStream();
    closeSessionLiveStream();
});

init();
