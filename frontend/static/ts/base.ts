export interface User {
  user_id: number;
  username: string;
  email: string;
  company_id: number;
  company_name?: string;
  role: string;
  ui_prefs?: { theme: string; language: string };
}

function applyTheme(): void {
  let theme = "auto";

  const stored = localStorage.getItem("user");
  if (stored) {
    try {
      const parsed = JSON.parse(stored);
      theme = parsed.user?.ui_prefs?.theme;
      if (!theme) {
        const savedTheme = localStorage.getItem("sfa-theme");
        theme = savedTheme || "auto";
      }
    } catch { /* stay auto */ }
  } else {
    const savedTheme = localStorage.getItem("sfa-theme");
    if (savedTheme) {
      theme = savedTheme;
    } else {
      theme = "auto";
    }
  }

  let resolved = theme;
  if (theme === "auto") {
    resolved = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  document.documentElement.dataset.theme = resolved;
}

applyTheme();

window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  const stored = localStorage.getItem("user");
  if (stored) {
    try {
      const parsed = JSON.parse(stored);
      if (parsed.user?.ui_prefs?.theme === "auto") {
        const resolved = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
        document.documentElement.dataset.theme = resolved;
      }
    } catch { /* ignore */ }
  }
});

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
    const storedUser = localStorage.getItem("user");
    if (storedUser) {
      const parsed = JSON.parse(storedUser);
      parsed.user.company_name = data.company_name;
      localStorage.setItem("user", JSON.stringify(parsed));
    }
    const companyTag = document.getElementById("company_tag");
    if (companyTag) {
      companyTag.textContent = data.company_name;
    }
  }
}

const storedUser = localStorage.getItem("user");

if (storedUser) {
  const data = JSON.parse(storedUser);

  const usernameElement =
    document.querySelector<HTMLDivElement>("#username_tag");

  if (usernameElement) {
    usernameElement.textContent = data.user.username;
  }

  const linkElement = document.querySelector<HTMLAnchorElement>("#home_link");

  if (linkElement) {
    let link: string = "none";

    if (data.user.role === "superadmin") {
      link = "/super-admin/dashboard";
    } else if (data.user.role === "admin") {
      link = "/admin/settings";
    } else if (data.user.role === "manager") {
      link = "/analytics";
    }

    initializeNav();

    linkElement.href = link;

    if (data.user.company_name) {
      const companyTag = document.getElementById("company_tag");
      if (companyTag) {
        companyTag.textContent = data.user.company_name;
      }
    }
  }
}

document.getElementById("logout_btn")?.addEventListener("click", async () => {
  await fetch("/logout", { method: "POST", credentials: "include" });
  localStorage.removeItem("user");
  window.location.href = "/login";
});

export function showToast(message: string, type: "success" | "error"): void {
  const toast = document.getElementById("toast_notification");
  const toastMessage = document.getElementById("toast_message");

  if (toast && toastMessage) {
    toastMessage.textContent = message;

    toast.className = "toast";
    toast.classList.add(type);
    toast.classList.add("show");

    setTimeout(() => {
      toast.classList.remove("show");
    }, 3000);
  }
}

export function confirmDoubleAction(
  message: string,
  onConfirm: () => void,
  label: string = "Delete",
): void {
  const modal = document.getElementById("global_confirm_modal");
  const msgEl = document.getElementById("confirm_message");
  const cancelBtn = document.getElementById("confirm_cancel_btn");
  const actionBtn = document.getElementById("confirm_action_btn");

  if (!modal || !msgEl || !cancelBtn || !actionBtn) return;

  msgEl.textContent = message;
  actionBtn.textContent = label;
  modal.style.display = "flex";

  let clickCount = 0;

  const handleAction = () => {
    clickCount++;
    if (clickCount === 1) {
      actionBtn.textContent = "Click again to confirm";
      actionBtn.style.backgroundColor = "var(--color-danger)";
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
  };

  actionBtn.addEventListener("click", handleAction);
  cancelBtn.addEventListener("click", handleCancel);
}

(window as any).showToast = showToast;
(window as any).confirmDoubleAction = confirmDoubleAction;

export function requireAuth(response: Response): boolean {
  if (response.status === 401) {
    localStorage.removeItem("user");
    window.location.href = "/login";
    return false;
  }
  return true;
}
(window as any).requireAuth = requireAuth;

export function escapeHtml(s: string): string {
  const d = document.createElement("div");
  d.textContent = s;
  return d.innerHTML;
}

export function getInitials(name: string): string {
  return name
    .split(/[\s_]+/)
    .map((w) => w[0])
    .join("")
    .toUpperCase()
    .slice(0, 2);
}

export function resolveTheme(theme: string): string {
  if (theme === "auto") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return theme;
}

export async function loadCompanyProfile(): Promise<{ company_name: string; plan: string; databases_count: number; managers_count: number; total_tables_count: number; total_storage_mb: number; logo: string | null } | null> {
  try {
    const res = await fetch("/api/admin/company", { credentials: "include" });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

const isLoginPage = window.location.pathname === "/login";
if (!isLoginPage && !localStorage.getItem("user")) {
  window.location.href = "/login";
}
