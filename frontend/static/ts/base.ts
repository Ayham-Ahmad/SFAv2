import { DEFAULT_PLAN_LIMITS, type PlanLimits } from "./types.js";

export type Theme = "dark" | "light";
export type StoredTheme = Theme | "auto";

export function resolveTheme(): Theme {
  const saved = localStorage.getItem("sfa-theme");
  if (saved === "dark") return "dark";
  if (saved === "light") return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(): void {
  document.documentElement.setAttribute("data-theme", resolveTheme());
}

export interface User {
  user_id: number;
  username: string;
  email: string;
  company_id: number;
  company_name?: string;
  role: string;
  ui_prefs?: { language: string; theme?: string };
}



async function initializeNav(): Promise<void> {
  const navBody = document.querySelector<HTMLDivElement>("#dynamic_nav");
  if (!navBody) return;

  const response = await fetch("/role");
  if (!response.ok) return;

  const data = await response.json();
  const role: string = data.role;

  const partialMap: Record<string, string> = {
    superadmin: "/partials/_sidebar_superadmin.html",
    admin: "/partials/_sidebar_admin.html",
    manager: "/partials/_sidebar_manager.html",
  };

  const path = partialMap[role];
  if (path) {
    const partialResponse = await fetch(path);
    if (partialResponse.ok) {
      navBody.innerHTML = await partialResponse.text();
    }
  }

  if (data.company_name) {
    const parsed = readStoredUser() as { user?: { company_name?: string } } | null;
    if (parsed && typeof parsed === "object") {
      (parsed as any).user = (parsed as any).user || {};
      (parsed as any).user.company_name = data.company_name;
      localStorage.setItem("user", JSON.stringify(parsed));
    }
    const companyTag = document.getElementById("company_tag");
    if (companyTag) {
      companyTag.textContent = data.company_name;
    }
  }

  if (data.logo) {
    const navLogo = document.getElementById("nav_logo_img") as HTMLImageElement | null;
    if (navLogo) {
      navLogo.src = data.logo;
    }
  }
}

interface StoredUser {
  user?: { username?: string; role?: string; company_name?: string };
}

const storedData = readStoredUser() as StoredUser | null;

if (storedData && storedData.user) {
  const data = storedData.user;

  const usernameElement =
    document.querySelector<HTMLDivElement>("#username_tag");

  if (usernameElement) {
    usernameElement.textContent = data.username || "";
  }

  initializeNav();

  if (data.company_name) {
    const companyTag = document.getElementById("company_tag");
    if (companyTag) {
      companyTag.textContent = data.company_name;
    }
  }
}

document.getElementById("logout_btn")?.addEventListener("click", async (e) => {
  e.preventDefault();
  await fetch("/logout", { method: "POST", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } });
  localStorage.removeItem("user");
  // The plan-limit warning must re-appear on the next login, so drop the
  // session-level dismiss flags recorded by the chat / dashboard banners.
  sessionStorage.removeItem("sfa_plan_warning_dismissed_chat");
  sessionStorage.removeItem("sfa_plan_warning_dismissed_dashboard");
  window.location.href = "/login";
});

const TOAST_VISIBLE_MS = 5000;
const TOAST_FADE_MS = 1600;

export function showToast(message: string, type: "success" | "error" | "info" | "warning"): void {
  const container = document.getElementById("toast_container");
  if (!container) return;

  // Each toast is its own element inside a bottom-right column: a new toast is
  // appended at the bottom and the older ones sit above it.
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  const toastMessage = document.createElement("span");
  toastMessage.textContent = message;
  toast.appendChild(toastMessage);
  container.appendChild(toast);

  // Force a reflow so the entry fade transition actually runs.
  toast.getBoundingClientRect();
  toast.classList.add("show");

  setTimeout(() => {
    toast.classList.remove("show");
    // Let the slow fade-out finish before removing the element.
    setTimeout(() => toast.remove(), TOAST_FADE_MS + 50);
  }, TOAST_VISIBLE_MS);
}

export function confirmDoubleAction(
  message: string,
  onConfirm: () => void,
  label: string = "Delete",
  doubleConfirm: boolean = true,
): void {
  const modal = document.getElementById("global_confirm_modal");
  const msgEl = document.getElementById("confirm_message");
  const cancelBtn = document.getElementById("confirm_cancel_btn");
  const actionBtn = document.getElementById("confirm_action_btn");

  if (!modal || !msgEl || !cancelBtn || !actionBtn) return;

  const returnFocusTo = document.activeElement as HTMLElement | null;
  msgEl.textContent = message;
  actionBtn.textContent = label;
  showModal(modal);
  actionBtn.focus();

  let clickCount = 0;

  const handleAction = () => {
    if (!doubleConfirm) {
      cleanup();
      onConfirm();
      return;
    }
    clickCount++;
    if (clickCount === 1) {
      actionBtn.textContent = "Click again to confirm";
      actionBtn.style.backgroundColor = "var(--negative)";
      actionBtn.style.color = "var(--bg-base)";
    } else if (clickCount === 2) {
      cleanup();
      onConfirm();
    }
  };

  const handleCancel = () => {
    cleanup();
  };

  const cleanup = () => {
    modal.style.display = "none";
    actionBtn.style.backgroundColor = "";
    actionBtn.style.color = "";
    actionBtn.removeEventListener("click", handleAction);
    cancelBtn.removeEventListener("click", handleCancel);
    modal.removeEventListener("keydown", handleKeydown);
    if (returnFocusTo) returnFocusTo.focus();
  };

  const handleKeydown = (e: KeyboardEvent) => {
    trapFocus(modal, e);
    if (e.key === "Escape") handleCancel();
  };
  modal.addEventListener("keydown", handleKeydown);

  actionBtn.addEventListener("click", handleAction);
  cancelBtn.addEventListener("click", handleCancel);
}

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea, input:not([type="hidden"]), select, [tabindex]:not([tabindex="-1"])';

/** Show a modal, move focus to its first focusable control (F-L13 focus-on-open). */
export function showModal(modalEl: HTMLElement | null): void {
  if (!modalEl) return;
  modalEl.style.display = "flex";
  const focusTarget = modalEl.querySelector<HTMLElement>(FOCUSABLE_SELECTOR);
  if (focusTarget) focusTarget.focus();
}

/** Hide a modal and return focus to the element that opened it (F-L13 focus-return). */
export function hideModal(modalEl: HTMLElement | null, returnFocusTo?: HTMLElement | null): void {
  if (!modalEl) return;
  modalEl.style.display = "none";
  if (returnFocusTo && document.contains(returnFocusTo)) returnFocusTo.focus();
}

/** Keep Tab focus inside an open modal (F-L13 Tab trap). */
export function trapFocus(modalEl: HTMLElement, event: KeyboardEvent): void {
  if (event.key !== "Tab") return;
  const focusables = Array.from(modalEl.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR));
  if (focusables.length === 0) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement as HTMLElement | null;
  if (event.shiftKey) {
    if (active === first || !modalEl.contains(active)) {
      event.preventDefault();
      last.focus();
    }
  } else if (active === last || !modalEl.contains(active)) {
    event.preventDefault();
    first.focus();
  }
}

/** Tab trap + Escape-to-close for a modal (F-L13). */
export function bindModalKeydown(modalEl: HTMLElement | null, onEscape: () => void): void {
  if (!modalEl) return;
  modalEl.addEventListener("keydown", (e: KeyboardEvent) => {
    trapFocus(modalEl, e);
    if (e.key === "Escape") onEscape();
  });
}

export function requireAuth(response: Response): boolean {
  if (response.status === 401) {
    localStorage.removeItem("user");
    window.location.href = "/login";
    return false;
  }
  return true;
}
(window as any).requireAuth = requireAuth;

export interface FetchJSONOptions {
  method?: string;
  headers?: Record<string, string>;
  body?: unknown;
  toastErrors?: boolean;
}

const CSRF_COOKIE = "csrf_token";
const CSRF_HEADER = "X-CSRF-Token";
const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/** Read the double-submit CSRF cookie so it can be echoed back as a header. */
export function getCsrfToken(): string {
  const match = document.cookie.match(new RegExp("(?:^|; )" + CSRF_COOKIE + "=([^;]*)"));
  return match ? decodeURIComponent(match[1]) : "";
}

/**
 * Shared fetch wrapper: JSON body in/out, 401 redirect, and — unlike bare
 * `await res.json()` — every failure path is handled (network errors, HTML
 * error bodies, invalid JSON) so the UI never gets stuck on "Loading.".
 * State-changing requests automatically carry the CSRF token (M30).
 */
export async function fetchJSON<T = unknown>(
  url: string,
  options: FetchJSONOptions = {},
): Promise<T> {
  const { method = "GET", headers = {}, body, toastErrors = true } = options;

  let response: Response;
  try {
    const upperMethod = method.toUpperCase();
    const passThrough = body instanceof FormData || body instanceof URLSearchParams;
    const allHeaders: Record<string, string> = passThrough
      ? { ...headers }
      : { "Content-Type": "application/json", ...headers };
    if (!SAFE_METHODS.has(upperMethod)) {
      allHeaders[CSRF_HEADER] = getCsrfToken();
    }
    response = await fetch(url, {
      method,
      credentials: "include",
      headers: allHeaders,
      body: body === undefined ? undefined : passThrough ? body : JSON.stringify(body),
    });
  } catch {
    if (toastErrors) showToast("Network error. Please try again.", "error");
    throw new Error("Network error");
  }

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const data = await response.json();
      if (data && typeof data === "object" && "detail" in data && typeof (data as any).detail === "string") {
        detail = (data as any).detail;
      }
    } catch {
      // Non-JSON error body (e.g. an HTML error page); keep the status message.
    }
    if (response.status === 401 && window.location.pathname !== "/login") {
      localStorage.removeItem("user");
      window.location.href = "/login";
    }
    if (toastErrors) showToast(detail, "error");
    throw new Error(detail);
  }

  try {
    return (await response.json()) as T;
  } catch {
    if (toastErrors) showToast("Server returned an invalid response.", "error");
    throw new Error("Invalid server response");
  }
}

export function escapeHtml(s: string): string {
  const d = document.createElement("div");
  d.textContent = s;
  return d.innerHTML;
}

const ALLOWED_TAGS = new Set([
  "p", "br", "strong", "em", "b", "i", "u", "s", "del",
  "ol", "ul", "li", "table", "thead", "tbody", "tfoot", "tr", "th", "td",
  "h1", "h2", "h3", "h4", "h5", "h6", "code", "pre", "blockquote",
  "a", "span", "div", "img", "hr", "sub", "sup", "details", "summary",
]);

const DENIED_TAGS = new Set([
  "script", "style", "iframe", "object", "embed", "link", "meta", "form",
  "input", "button", "svg", "math", "template", "video", "audio", "source",
  "track", "base", "noscript", "applet", "frame", "frameset", "textarea",
  "select", "option",
]);

function sanitizeUrl(value: string): boolean {
  const v = value.trim().toLowerCase();
  if (!v) return true;
  return /^(https?:|mailto:|data:image\/(png|jpe?g|webp|gif);base64,|\/|#)/.test(v);
}

function sanitizeNode(node: Node): void {
  if (node.nodeType !== Node.ELEMENT_NODE) return;
  const el = node as HTMLElement;
  const tag = el.tagName.toLowerCase();
  if (DENIED_TAGS.has(tag)) {
    el.remove();
    return;
  }
  for (const child of Array.from(el.children)) sanitizeNode(child);
  for (const attr of Array.from(el.attributes)) {
    const name = attr.name.toLowerCase();
    if (name.startsWith("on") || name === "style" || name === "srcdoc" || name === "srcset") {
      el.removeAttribute(attr.name);
      continue;
    }
    if ((name === "href" || name === "src") && !sanitizeUrl(attr.value)) {
      el.removeAttribute(attr.name);
    }
  }
  if (!ALLOWED_TAGS.has(tag)) {
    const parent = el.parentNode;
    if (parent) {
      while (el.firstChild) parent.insertBefore(el.firstChild, el);
      el.remove();
    }
  }
}

export function sanitizeHtml(html: string): string {
  const host = document.createElement("div");
  host.innerHTML = html;
  for (const child of Array.from(host.children)) sanitizeNode(child);
  return host.innerHTML;
}

export function readStoredUser(): unknown {
  const raw = localStorage.getItem("user");
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function getInitials(name: string): string {
  return name
    .split(/[\s_]+/)
    .map((w) => w[0])
    .join("")
    .toUpperCase()
    .slice(0, 2);
}

export interface CompanyProfile {
  company_id: number;
  company_name: string;
  plan: string;
  plan_limits?: PlanLimits;
  databases_count: number;
  managers_count: number;
  total_tables_count: number;
  total_storage_mb: number;
  logo: string | null;
}

/** Shared /api/admin/company fetch (F-L14): all pages read the same endpoint. */
export async function fetchCompany<T = CompanyProfile>(): Promise<T | null> {
  try {
    return await fetchJSON<T>("/api/admin/company", { toastErrors: false });
  } catch {
    return null;
  }
}

/**
 * Read the plan's quotas straight from the company payload (the backend is the
 * single source of truth for PLAN_LIMITS). Falls back to the Free-plan
 * defaults when the payload is missing/malformed so the UI never crashes or
 * shows NaN on a partial/bad response.
 */
export function getPlanLimits(
  company: { plan_limits?: Partial<PlanLimits> | null } | null | undefined,
): PlanLimits {
  const raw = company?.plan_limits;
  if (!raw || typeof raw !== "object") {
    console.warn("getPlanLimits: plan_limits missing from company payload, using defaults");
    return { ...DEFAULT_PLAN_LIMITS };
  }
  const num = (v: unknown, fb: number): number =>
    typeof v === "number" && Number.isFinite(v) ? v : fb;
  return {
    dbs: num(raw.dbs, DEFAULT_PLAN_LIMITS.dbs),
    managers: num(raw.managers, DEFAULT_PLAN_LIMITS.managers),
    tables: num(raw.tables, DEFAULT_PLAN_LIMITS.tables),
    storage_mb: num(raw.storage_mb, DEFAULT_PLAN_LIMITS.storage_mb),
  };
}

/** Shared date formatting (F-L16): one locale/format, one fallback everywhere. */
export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "Never";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Never";
  return d.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
}

/** Date cell with a hover tooltip: the date, and the exact time (hh:mm:ss) below it. */
export function formatDateCell(iso: string | null | undefined): string {
  if (!iso) return "Never";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Never";
  const date = formatDate(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  return `<span class="dt-cell" data-date="${date}" data-time="${time}">${date}</span>`;
}

/**
 * Global styled tooltip for `data-tooltip` elements (replaces the unstylable
 * native `title` tooltip so every tooltip shares the theme). One floating
 * element, positioned by event delegation on mouseover/mouseout.
 */
function initGlobalTooltip() {
  let tooltip = document.getElementById("sfa_tooltip");
  if (!tooltip) {
    tooltip = document.createElement("div");
    tooltip.id = "sfa_tooltip";
    tooltip.className = "tooltip-global";
    document.body.appendChild(tooltip);
  }

  let host: HTMLElement | null = null;

  const show = (el: HTMLElement, text: string) => {
    tooltip!.textContent = text;
    tooltip!.style.visibility = "visible";
    tooltip!.style.opacity = "0";
    const r = el.getBoundingClientRect();
    const tw = tooltip!.offsetWidth;
    const th = tooltip!.offsetHeight;
    let left = r.left + r.width / 2 - tw / 2;
    left = Math.max(8, Math.min(left, window.innerWidth - tw - 8));
    let top = r.top - th - 8;
    if (top < 8) top = r.bottom + 8;
    tooltip!.style.left = `${left}px`;
    tooltip!.style.top = `${top}px`;
    tooltip!.style.opacity = "1";
  };

  const hide = () => {
    host = null;
    tooltip!.style.opacity = "0";
    tooltip!.style.visibility = "hidden";
  };

  document.addEventListener("mouseover", (e) => {
    const target = e.target as HTMLElement;
    const el = target.closest("[data-tooltip]") as HTMLElement | null;
    if (!el) return;
    const text = el.getAttribute("data-tooltip") || "";
    if (!text) return;
    if (host !== el) show(el, text);
    host = el;
  });

  document.addEventListener("mouseout", (e) => {
    const target = e.target as HTMLElement;
    const related = (e as MouseEvent).relatedTarget as Node | null;
    if (related && target.contains(related)) return;
    hide();
  });
}

/**
 * The sidebar is permanently collapsed to an icon-only rail (user decision:
 * no expand/collapse interaction, no toggle arrow).
 */
function initNavCollapse(): void {
  document.body.classList.add("nav-collapsed");
}

applyTheme();
initGlobalTooltip();
initNavCollapse();

window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
  const saved = localStorage.getItem("sfa-theme");
  if (!saved || saved === "auto") applyTheme();
});

const PUBLIC_PATHS = new Set(["/login", "/forgot-password", "/reset-password"]);
if (!PUBLIC_PATHS.has(window.location.pathname) && !localStorage.getItem("user")) {
  window.location.href = "/login";
}
