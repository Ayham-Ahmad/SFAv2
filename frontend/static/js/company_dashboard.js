import { showToast, confirmDoubleAction, fetchJSON, getCsrfToken } from "./base.js";
import { countGraphs, loadPinnedGraphs, loadSavedGraphs, startPinnedLiveStream, closePinnedLiveStream, } from "./graphs.js";
function refreshGraphsCount() {
    const container = document.getElementById("graphs_container");
    const count = document.getElementById("graphs_count");
    const empty = document.getElementById("graphs_empty");
    const n = countGraphs(container);
    if (count)
        count.textContent = n > 0 ? `${n} chart${n > 1 ? "s" : ""}` : "";
    if (empty)
        empty.style.display = n > 0 ? "none" : "flex";
}
const GRAPH_COLS_KEY = "sfa_graph_cols";
// Layout control: 1-4 graphs per row. Choice persists in localStorage and is
// applied via a CSS var on the container (cards reflow automatically).
function setupGraphColumnSwitch() {
    const container = document.getElementById("graphs_container");
    const buttons = Array.from(document.querySelectorAll(".graphs-col-btn"));
    if (!container || buttons.length === 0)
        return;
    let cols = parseInt(localStorage.getItem(GRAPH_COLS_KEY) || "1", 10);
    if (Number.isNaN(cols) || cols < 1 || cols > 4)
        cols = 1;
    const apply = (n) => {
        container.style.setProperty("--graph-cols", String(n));
        for (const b of buttons)
            b.classList.toggle("active", b.dataset.cols === String(n));
    };
    apply(cols);
    for (const b of buttons) {
        b.addEventListener("click", () => {
            const n = parseInt(b.dataset.cols || "1", 10);
            localStorage.setItem(GRAPH_COLS_KEY, String(n));
            apply(n);
        });
    }
}
function wireDeleteAll() {
    const btn = document.getElementById("graphs_delete_all");
    if (!btn)
        return;
    btn.addEventListener("click", () => {
        const container = document.getElementById("graphs_container");
        if (!container || countGraphs(container) === 0) {
            showToast("No graphs to delete", "info");
            return;
        }
        confirmDoubleAction("Delete ALL graphs? This cannot be undone.", async () => {
            try {
                const res = await fetch("/api/graphs/session", {
                    method: "DELETE",
                    credentials: "include",
                    headers: { "X-CSRF-Token": getCsrfToken() },
                });
                if (!window.requireAuth(res))
                    return;
                if (!res.ok) {
                    showToast("Failed to delete graphs", "error");
                    return;
                }
                loadSavedGraphs(container, { onDeleted: refreshGraphsCount }).then(() => refreshGraphsCount());
                showToast("All graphs deleted", "success");
            }
            catch {
                showToast("Failed to delete graphs", "error");
            }
        }, "Delete all", false);
    });
}
const PLAN_WARNING_DISMISS_KEY = "sfa_plan_warning_dismissed_dashboard";
function wirePlanWarningDismiss() {
    const banner = document.getElementById("dashboard_plan_warning");
    const closeBtn = document.getElementById("dashboard_plan_warning_close");
    if (!banner || !closeBtn)
        return;
    closeBtn.addEventListener("click", () => {
        banner.hidden = true;
        sessionStorage.setItem(PLAN_WARNING_DISMISS_KEY, "1");
    });
}
async function loadPlanGraceWarning() {
    const banner = document.getElementById("dashboard_plan_warning");
    const text = document.getElementById("dashboard_plan_warning_text");
    if (!banner || !text)
        return;
    if (sessionStorage.getItem(PLAN_WARNING_DISMISS_KEY))
        return;
    try {
        const status = await fetchJSON("/api/chat/status", { toastErrors: false });
        if (status.plan_over_limits && status.plan_message) {
            text.textContent = status.plan_message;
            banner.hidden = false;
        }
    }
    catch {
        /* non-fatal — the banner is informational only */
    }
}
async function init() {
    const pinnedContainer = document.getElementById("pinned_graphs_container");
    const graphsContainer = document.getElementById("graphs_container");
    wirePlanWarningDismiss();
    loadPlanGraceWarning();
    if (pinnedContainer) {
        await loadPinnedGraphs(pinnedContainer);
        startPinnedLiveStream(pinnedContainer);
    }
    if (graphsContainer) {
        await loadSavedGraphs(graphsContainer, { onDeleted: refreshGraphsCount });
        refreshGraphsCount();
        setupGraphColumnSwitch();
        wireDeleteAll();
    }
}
window.addEventListener("pagehide", () => {
    closePinnedLiveStream();
});
init();
