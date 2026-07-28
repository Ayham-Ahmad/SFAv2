const cards = {};
const prev = {};
function initCards() {
    const ids = ["cost_card", "users_card", "companies_card", "databases_card", "interactions_card"];
    for (const id of ids) {
        const el = document.querySelector(`#${id}`);
        if (el)
            cards[id] = el;
    }
}
function updateCards(details) {
    const mapping = {
        cost_card: `$${details.llm_cost.toFixed(2)}`,
        users_card: String(details.active_users),
        companies_card: String(details.companies),
        databases_card: String(details.active_databases),
        interactions_card: String(details.total_interactions),
    };
    for (const [id, value] of Object.entries(mapping)) {
        const el = cards[id];
        if (!el)
            continue;
        if (prev[id] !== undefined && prev[id] !== value) {
            const card = el.closest(".card");
            if (card) {
                card.classList.remove("pulse");
                void card.offsetWidth;
                card.classList.add("pulse");
            }
        }
        el.textContent = value;
        prev[id] = value;
    }
}
async function initialFetch() {
    const response = await fetch("/api/super-admin/dashboard/stats", {
        credentials: "include",
    });
    if (response.ok) {
        const details = await response.json();
        updateCards(details);
    }
}
function connectSSE() {
    const source = new EventSource("/api/super-admin/dashboard/stream");
    source.onmessage = (event) => {
        try {
            const details = JSON.parse(event.data);
            updateCards(details);
        }
        catch {
            // skip malformed
        }
    };
    source.onerror = () => {
        source.close();
        setTimeout(connectSSE, 3000);
    };
}
async function loadNotifications() {
    const container = document.getElementById("notifications_list");
    const markAllBtn = document.getElementById("notif_mark_all");
    if (!container)
        return;
    try {
        const res = await fetch("/api/super-admin/notifications", { credentials: "include" });
        if (!res.ok)
            return;
        const notifications = await res.json();
        if (notifications.length === 0) {
            container.innerHTML = '<div style="color:var(--text-muted);font-size:13px;">No notifications.</div>';
            return;
        }
        const hasUnread = notifications.some((n) => !n.read);
        if (markAllBtn)
            markAllBtn.style.display = hasUnread ? "" : "none";
        container.innerHTML = "";
        for (const n of notifications) {
            const div = document.createElement("div");
            div.style.cssText = `display:flex;justify-content:space-between;align-items:center;padding:8px 10px;border-bottom:1px solid var(--border-default);${n.read ? "opacity:0.6;" : ""}`;
            const levelColors = { warning: "var(--accent-gold)", error: "var(--color-danger)", info: "var(--text-muted)" };
            const dot = `<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${levelColors[n.level] || "var(--text-muted)"};margin-right:8px;flex-shrink:0;"></span>`;
            const time = new Date(n.created_at).toLocaleString();
            div.innerHTML = `<div style="display:flex;align-items:flex-start;gap:4px;flex:1;font-size:13px;">${dot}<div><div>${escapeHtml(n.message)}</div><div style="color:var(--text-muted);font-size:11px;margin-top:2px;">${escapeHtml(time)}</div></div></div>`;
            container.appendChild(div);
        }
        if (markAllBtn) {
            markAllBtn.onclick = async () => {
                await fetch("/api/super-admin/notifications/read-all", { method: "POST", credentials: "include" });
                loadNotifications();
            };
        }
    }
    catch {
        container.innerHTML = '<div style="color:var(--text-muted);font-size:13px;">Failed to load notifications.</div>';
    }
}
function escapeHtml(s) {
    const d = document.createElement("div");
    d.textContent = s;
    return d.innerHTML;
}
document.addEventListener("DOMContentLoaded", async () => {
    initCards();
    await initialFetch();
    connectSSE();
    loadNotifications();
    setInterval(loadNotifications, 30000);
});
export {};
