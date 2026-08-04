import { escapeHtml, fetchJSON, getCsrfToken, formatDate } from "./base.js";

const POLL_MS = 20000;

const KIND_COLORS: Record<string, string> = {
  system: "var(--negative)",
  announcement: "var(--warning)",
  reply: "var(--positive)",
};

interface BellNotification {
  notification_id: number;
  message: string;
  level: string;
  source?: string | null;
  details?: string | null;
  created_at: string | null;
  read: boolean;
}

function bellEls() {
  return {
    bell: document.getElementById("notif_bell") as HTMLButtonElement | null,
    badge: document.getElementById("notif_bell_badge") as HTMLSpanElement | null,
    dropdown: document.getElementById("notif_bell_dropdown") as HTMLDivElement | null,
    list: document.getElementById("notif_bell_list") as HTMLDivElement | null,
    markAll: document.getElementById("notif_bell_mark_all") as HTMLButtonElement | null,
    clearAll: document.getElementById("notif_bell_clear_all") as HTMLButtonElement | null,
  };
}

function formatTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${formatDate(iso)} · ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function levelLabel(level: string): string {
  const label = level || "info";
  return label.charAt(0).toUpperCase() + label.slice(1);
}

async function refreshBadge(): Promise<void> {
  const els = bellEls();
  if (!els.bell || !els.badge) return;
  try {
    const data = await fetchJSON<{ unread: number; kind?: string }>("/api/notifications/count", { toastErrors: false });
    const unread = data.unread || 0;
    els.badge.textContent = "";
    els.badge.style.display = unread > 0 ? "" : "none";
    els.badge.style.backgroundColor = KIND_COLORS[data.kind || "system"] || "var(--negative)";
    if (els.markAll) els.markAll.style.display = unread > 0 ? "" : "none";
    els.bell.setAttribute("aria-label", `Notifications${unread > 0 ? ` (${unread} unread)` : ""}`);
  } catch {
    return;
  }
}

async function loadList(): Promise<void> {
  const els = bellEls();
  if (!els.list) return;
  try {
    const notifications: BellNotification[] = await fetchJSON<BellNotification[]>("/api/notifications", { toastErrors: false });
    if (els.clearAll) els.clearAll.style.display = notifications.length > 0 ? "" : "none";
    if (notifications.length === 0) {
      els.list.innerHTML = '<div class="notif-bell-empty">No notifications.</div>';
      return;
    }
    els.list.innerHTML = notifications.map((n) => `
      <div class="notif-bell-item ${n.read ? "" : "unread"}" data-id="${n.notification_id}">
        <div class="nb-title">${escapeHtml(levelLabel(n.level))}: ${escapeHtml(n.message)}</div>
        ${n.details ? `<div class="nb-details">${escapeHtml(n.details)}</div>` : ""}
        <span class="nb-time">${formatTime(n.created_at)}</span>
      </div>
    `).join("");

    els.list.querySelectorAll<HTMLDivElement>(".notif-bell-item").forEach((item) => {
      item.addEventListener("click", async () => {
        const id = Number(item.dataset.id);
        const target = notifications.find((n) => n.notification_id === id);
        if (target && !target.read) {
          await fetch(`/api/notifications/${id}/read`, {
            method: "POST",
            credentials: "include",
            headers: { "X-CSRF-Token": getCsrfToken() },
          }).catch(() => undefined);
          loadList();
          refreshBadge();
        }
      });
    });
  } catch {
    els.list.innerHTML = '<div class="notif-bell-empty">Failed to load notifications.</div>';
  }
}

function toggleDropdown(force?: boolean): void {
  const els = bellEls();
  if (!els.bell || !els.dropdown) return;
  const open = force ?? els.dropdown.style.display !== "flex";
  els.dropdown.style.display = open ? "flex" : "none";
  els.bell.setAttribute("aria-expanded", String(open));
  if (open) {
    loadList();
    refreshBadge();
  }
}

function bindBell(): void {
  const els = bellEls();
  if (!els.bell) return;

  els.bell.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleDropdown();
  });

  els.markAll?.addEventListener("click", async (e) => {
    e.stopPropagation();
    await fetch("/api/notifications/read-all", {
      method: "POST",
      credentials: "include",
      headers: { "X-CSRF-Token": getCsrfToken() },
    }).catch(() => undefined);
    loadList();
    refreshBadge();
  });

  els.clearAll?.addEventListener("click", async (e) => {
    e.stopPropagation();
    await fetch("/api/notifications/", {
      method: "DELETE",
      credentials: "include",
      headers: { "X-CSRF-Token": getCsrfToken() },
    }).catch(() => undefined);
    loadList();
    refreshBadge();
  });

  document.addEventListener("click", (e) => {
    if (els.dropdown && els.dropdown.style.display === "flex") {
      const target = e.target as Node;
      if (!els.dropdown.contains(target)) toggleDropdown(false);
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") toggleDropdown(false);
  });
}

bindBell();
refreshBadge();
setInterval(refreshBadge, POLL_MS);
