import { escapeHtml, fetchJSON, getCsrfToken, confirmDoubleAction, formatDateCell } from "./base.js";
import type { DashboardStatus } from "./types.js";

const cards: Record<string, HTMLDivElement> = {};
const prev: Record<string, string> = {};
const RECONNECT_BASE_MS = 3000;
const RECONNECT_MAX_MS = 30000;
let reconnectAttempts = 0;
let reconnectTimer: number | undefined;

function initCards(): void {
  const ids = ["cost_card", "users_card", "companies_card", "databases_card", "interactions_card"];
  for (const id of ids) {
    const el = document.querySelector<HTMLDivElement>(`#${id}`);
    if (el) cards[id] = el;
  }
}

function updateCards(details: DashboardStatus): void {
  const mapping: Record<string, string> = {
    cost_card: `$${details.llm_cost.toFixed(2)}`,
    users_card: String(details.active_users),
    companies_card: String(details.companies),
    databases_card: String(details.active_databases),
    interactions_card: String(details.total_interactions),
  };

  for (const [id, value] of Object.entries(mapping)) {
    const el = cards[id];
    if (!el) continue;
    if (prev[id] !== undefined && prev[id] !== value) {
      const card = el.closest<HTMLDivElement>(".card");
      if (card) {
        card.classList.remove("pulse");
        void card.offsetWidth;
        card.classList.add("pulse");
      }
    }
    el.textContent = value;
    prev[id] = value;
  }

  const costCard = cards["cost_card"];
  if (costCard) {
    const breakdown = Object.entries(details.cost_by_provider || {});
    costCard.setAttribute(
      "data-tooltip",
      breakdown.length > 0
        ? breakdown.map(([p, v]) => `${p}: $${v.toFixed(2)}`).join("\n")
        : "No provider cost data yet.",
    );
  }
}

async function initialFetch(): Promise<void> {
  try {
    const details: DashboardStatus = await fetchJSON<DashboardStatus>("/api/super-admin/dashboard/stats");
    updateCards(details);
  } catch {
    return;
  }
}

function connectSSE(): void {
  const source = new EventSource("/api/super-admin/dashboard/stream");

  source.onmessage = (event) => {
    reconnectAttempts = 0;
    try {
      const details: DashboardStatus = JSON.parse(event.data);
      updateCards(details);
      loadNotifications();
    } catch {
      // skip malformed
    }
  };

  source.onerror = () => {
    // F-L7: exponential backoff (3s → 30s cap), reset on first successful message.
    source.close();
    reconnectAttempts += 1;
    const delay = Math.min(RECONNECT_BASE_MS * Math.pow(2, reconnectAttempts - 1), RECONNECT_MAX_MS);
    reconnectTimer = window.setTimeout(connectSSE, delay);
  };
}

interface Notification {
  notification_id: number;
  message: string;
  level: string;
  source?: string | null;
  details?: string | null;
  entity_id?: number | null;
  created_at: string;
  read: boolean;
  sender_username?: string | null;
}

interface ThreadMessage {
  notification_id: number;
  message: string;
  level: string;
  source?: string | null;
  created_at: string;
}

const LEVEL_COLORS: Record<string, string> = {
  warning: "var(--accent-primary)",
  error: "var(--negative)",
  info: "var(--text-muted)",
};

function levelLabel(level: string): string {
  const label = level || "info";
  return label.charAt(0).toUpperCase() + label.slice(1);
}

const SOURCE_LABELS: Record<string, string> = {
  contact: "Contact message",
  announcement: "Announcement",
  reply: "Reply",
  read_receipt: "Read receipt",
};

function sourceLabel(source: string | null | undefined): string {
  if (!source) return "System";
  return SOURCE_LABELS[source] || source.charAt(0).toUpperCase() + source.slice(1);
}

function sourcePill(n: Notification): string {
  const label =
    n.source === "contact"
      ? (n.sender_username || "Contact")
      : sourceLabel(n.source);
  return `<span class="notif-source" title="${escapeHtml(label)}">${escapeHtml(label)}</span>`;
}

function messageSubject(n: Notification): string {
  const msg = n.message || "";
  if (n.source === "contact") {
    return msg.replace(/^\[[^\]]*\]\s*/, "");
  }
  return msg;
}

function fullMessage(n: Notification): string {
  if (n.details && n.details.trim()) {
    return n.details.replace(/\n*From:.*$/g, "").trim();
  }
  return n.message || "";
}

async function loadUnreadBadge(): Promise<void> {
  const badge = document.getElementById("notif_badge");
  const markAllBtn = document.getElementById("notif_mark_all");
  if (!badge) return;
  try {
    const data = await fetchJSON<{ unread: number }>("/api/super-admin/notifications/count", { toastErrors: false });
    badge.textContent = String(data.unread || 0);
    badge.style.display = data.unread > 0 ? "" : "none";
    if (markAllBtn) markAllBtn.style.display = data.unread > 0 ? "" : "none";
  } catch {
    return;
  }
}

function openNotificationModal(n: Notification): void {
  const modal = document.getElementById("notif_modal");
  const title = document.getElementById("notif_modal_title");
  const body = document.getElementById("notif_modal_body");
  if (!modal || !body) return;
  if (title) title.textContent = levelLabel(n.level);
  const color = LEVEL_COLORS[n.level] || "var(--text-muted)";
  const time = formatDateCell(n.created_at);
  const source = sourceLabel(n.source);
  const details = n.details && n.details.trim() ? n.details : "No additional details.";
  body.innerHTML = `
    <div class="notif-modal-row">
      <span class="notif-modal-label">Level</span>
      <span class="notif-modal-value"><span class="notif-level-dot" style="background:${color};"></span> ${escapeHtml(levelLabel(n.level))}</span>
    </div>
    <div class="notif-modal-row">
      <span class="notif-modal-label">Source</span>
      <span class="notif-modal-value">${escapeHtml(source)}</span>
    </div>
    <div class="notif-modal-row">
      <span class="notif-modal-label">Time</span>
      <span class="notif-modal-value">${time}</span>
    </div>
    <div class="notif-modal-row">
      <span class="notif-modal-label">Message</span>
      <span class="notif-modal-value">${escapeHtml(n.message)}</span>
    </div>
    <div class="notif-modal-details">${escapeHtml(details)}</div>
  `;
  const threadWrap = document.getElementById("notif_thread");
  if (threadWrap) {
    const isContact = n.source === "contact";
    threadWrap.style.display = isContact ? "" : "none";
    if (isContact) loadThread(n.notification_id);
  }
  modal.style.display = "flex";
}

async function loadThread(notificationId: number): Promise<void> {
  const list = document.getElementById("notif_thread_list");
  const input = document.getElementById("notif_reply_input") as HTMLTextAreaElement | null;
  const sendBtn = document.getElementById("notif_reply_btn") as HTMLButtonElement | null;
  if (!list || !input || !sendBtn) return;
  input.value = "";
  try {
    const thread: ThreadMessage[] = await fetchJSON<ThreadMessage[]>(`/api/super-admin/notifications/${notificationId}/thread`, { toastErrors: false });
    list.innerHTML = thread.map((m) => {
      const isUser = m.source === "contact";
      return `
        <div class="notif-thread-row ${isUser ? "from-user" : "from-team"}">
          <span class="notif-thread-who">${isUser ? "User" : "Team"}</span>
          <span class="notif-thread-text">${escapeHtml(m.message)}</span>
          <span class="notif-thread-time">${escapeHtml(new Date(m.created_at).toLocaleString())}</span>
        </div>
      `;
    }).join("");
    sendBtn.onclick = async () => {
      const message = input.value.trim();
      if (!message) return;
      try {
        const headers: Record<string, string> = { "Content-Type": "application/json", "X-CSRF-Token": getCsrfToken() };
        await fetch(`/api/super-admin/notifications/${notificationId}/reply`, {
          method: "POST",
          credentials: "include",
          headers,
          body: JSON.stringify({ message }),
        });
        loadThread(notificationId);
      } catch {
        return;
      }
    };
  } catch {
    list.innerHTML = '<div class="notif-bell-empty">Failed to load thread.</div>';
  }
}

function closeNotificationModal(): void {
  const modal = document.getElementById("notif_modal");
  if (modal) modal.style.display = "none";
}

async function loadNotifications(): Promise<void> {
  const container = document.getElementById("notifications_list");
  if (!container) return;

  try {
    const notifications: Notification[] = await fetchJSON<Notification[]>("/api/super-admin/notifications", { toastErrors: false });

    loadUnreadBadge();

    if (notifications.length === 0) {
      container.innerHTML = '<div class="notif-empty">No notifications.</div>';
      const clearAllBtn = document.getElementById("notif_clear_all");
      if (clearAllBtn) clearAllBtn.style.display = "none";
      return;
    }

    const clearAllBtn = document.getElementById("notif_clear_all");
    if (clearAllBtn) clearAllBtn.style.display = "";

    const rows = notifications.map((n) => {
      const color = LEVEL_COLORS[n.level] || "var(--text-muted)";
      const time = formatDateCell(n.created_at);
      const readClass = n.read ? "notif-read" : "notif-unread";
      return `
        <tr class="${readClass}" data-id="${n.notification_id}">
          <td><span class="notif-level"><span class="notif-level-dot" style="background:${color};"></span>${escapeHtml(levelLabel(n.level))}</span></td>
          <td>
            <div class="notif-msg-subject">${escapeHtml(messageSubject(n))}</div>
            <div class="notif-msg-full">${escapeHtml(fullMessage(n))}</div>
          </td>
          <td>${sourcePill(n)}</td>
          <td class="notif-time">${time}</td>
        </tr>
      `;
    }).join("");

    container.innerHTML = `
      <table class="notif-table">
        <colgroup>
          <col style="width:100px">
          <col>
          <col style="width:150px">
          <col style="width:130px">
        </colgroup>
        <thead>
          <tr><th>Level</th><th>Message</th><th>Source</th><th>Time</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
    `;

    container.querySelectorAll<HTMLTableRowElement>("tbody tr").forEach((row) => {
      row.addEventListener("click", () => {
        const id = Number(row.dataset.id);
        const n = notifications.find((item) => item.notification_id === id);
        if (!n) return;
        openNotificationModal(n);
        if (!n.read) {
          fetch(`/api/super-admin/notifications/${id}/read`, { method: "POST", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } }).catch(() => undefined);
          loadNotifications();
        }
      });
    });
  } catch {
    container.innerHTML = '<div class="notif-empty">Failed to load notifications.</div>';
  }
}

function bindMarkAll(): void {
  const markAllBtn = document.getElementById("notif_mark_all");
  markAllBtn?.addEventListener("click", async () => {
    try {
      await fetch("/api/super-admin/notifications/read-all", { method: "POST", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } });
    } catch {
      return;
    }
    loadNotifications();
  });
}

function bindClearAll(): void {
  const clearAllBtn = document.getElementById("notif_clear_all");
  clearAllBtn?.addEventListener("click", () => {
    confirmDoubleAction(
      "Delete ALL notifications permanently? This cannot be undone.",
      async () => {
        try {
          await fetch("/api/super-admin/notifications", { method: "DELETE", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } });
        } catch {
          return;
        }
        loadNotifications();
      },
      "Clear all",
      false,
    );
  });
}

function bindModalClose(): void {
  const closeBtn = document.getElementById("notif_modal_close");
  const modal = document.getElementById("notif_modal");
  closeBtn?.addEventListener("click", closeNotificationModal);
  modal?.addEventListener("click", (e) => {
    if (e.target === modal) closeNotificationModal();
  });
}

initCards();
bindMarkAll();
bindClearAll();
bindModalClose();
await initialFetch();
connectSSE();
loadNotifications();
setInterval(loadNotifications, 30000);
