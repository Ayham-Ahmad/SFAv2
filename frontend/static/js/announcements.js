import { escapeHtml, fetchJSON, getCsrfToken, showModal, hideModal, bindModalKeydown, showToast, confirmDoubleAction, formatDateCell } from "./base.js";
const LEVEL_COLORS = {
    warning: "var(--accent-primary)",
    error: "var(--negative)",
    info: "var(--text-muted)",
};
function levelLabel(level) {
    const label = level || "info";
    return label.charAt(0).toUpperCase() + label.slice(1);
}
function formatTime(iso) {
    return formatDateCell(iso);
}
async function loadAnnouncements() {
    const container = document.getElementById("announcements_table_body");
    if (!container)
        return;
    try {
        const announcements = await fetchJSON("/api/super-admin/announcements", { toastErrors: false });
        if (announcements.length === 0) {
            container.innerHTML = '<tr><td colspan="5" class="empty-cell">No announcements yet.</td></tr>';
            return;
        }
        container.innerHTML = announcements.map((a) => {
            const color = LEVEL_COLORS[a.level] || "var(--text-muted)";
            const details = a.details && a.details.trim() ? a.details : "—";
            return `
        <tr>
          <td><span class="notif-level"><span class="notif-level-dot" style="background:${color};"></span>${escapeHtml(levelLabel(a.level))}</span></td>
          <td><span class="cell-truncate" data-tooltip="${escapeHtml(a.message)}">${escapeHtml(a.message)}</span></td>
          <td><span class="cell-truncate cell-truncate-details" data-tooltip="${escapeHtml(details)}">${escapeHtml(details)}</span></td>
          <td class="notif-time">${formatTime(a.created_at)}</td>
          <td class="announcement-actions">
            <button type="button" class="announcement-delete" data-id="${a.notification_id}">Delete</button>
          </td>
        </tr>
      `;
        }).join("");
        container.querySelectorAll("button.announcement-delete").forEach((btn) => {
            btn.addEventListener("click", () => {
                const id = Number(btn.dataset.id);
                confirmDoubleAction("Delete this announcement from every user's notification bell? This cannot be undone.", async () => {
                    try {
                        const res = await fetch(`/api/super-admin/announcements/${id}`, {
                            method: "DELETE",
                            credentials: "include",
                            headers: { "X-CSRF-Token": getCsrfToken() },
                        });
                        if (!res.ok)
                            throw new Error(`Failed to delete announcement (${res.status}).`);
                        showToast("Announcement deleted.", "success");
                        loadAnnouncements();
                    }
                    catch {
                        showToast("Failed to delete announcement.", "error");
                    }
                }, "Delete", false);
            });
        });
    }
    catch {
        container.innerHTML = '<tr><td colspan="5" class="empty-cell">Failed to load announcements.</td></tr>';
    }
}
function bindModal() {
    const modal = document.getElementById("announcement_modal");
    const form = document.getElementById("announcement_form");
    if (!modal || !form)
        return;
    document.getElementById("new_announcement_btn")?.addEventListener("click", () => {
        form.reset();
        showModal(modal);
    });
    document.getElementById("announcement_modal_cancel")?.addEventListener("click", () => hideModal(modal));
    bindModalKeydown(modal, () => hideModal(modal));
    modal.addEventListener("click", (e) => {
        if (e.target === modal)
            hideModal(modal);
    });
    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const message = form.elements.namedItem("message").value.trim();
        const details = form.elements.namedItem("details").value.trim();
        const level = form.elements.namedItem("level").value;
        if (!message) {
            showToast("Announcement message is required.", "warning");
            return;
        }
        try {
            const headers = { "Content-Type": "application/json", "X-CSRF-Token": getCsrfToken() };
            const res = await fetch("/api/super-admin/announcements", {
                method: "POST",
                credentials: "include",
                headers,
                body: JSON.stringify({ message, details, level }),
            });
            if (!res.ok)
                throw new Error(`Failed to post announcement (${res.status}).`);
            hideModal(modal);
            showToast("Announcement posted.", "success");
            loadAnnouncements();
        }
        catch {
            showToast("Failed to post announcement.", "error");
        }
    });
}
bindModal();
loadAnnouncements();
