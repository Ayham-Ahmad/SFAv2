import { showToast, getInitials, applyTheme } from "./base.js";

interface UserProfile {
  user_id: number;
  username: string;
  email: string;
  role: string;
  company_id: number;
  user_created_at: string;
  last_login: string | null;
  ui_prefs: { language: string; theme?: string };
  avatar: string | null;
}

interface CompanyProfile {
  company_id: number;
  company_name: string;
  plan: string;
  managers_count: number;
  databases_count: number;
  total_tables_count: number;
  total_storage_mb: number;
  logo: string | null;
}

function formatDate(iso: string | null): string {
  if (!iso) return "N/A";
  const d = new Date(iso);
  return d.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
}

function isManager(): boolean {
  const stored = localStorage.getItem("user");
  if (!stored) return false;
  try {
    return JSON.parse(stored).user?.role === "manager";
  } catch {
    return false;
  }
}

let originalUsername = "";
let currentUiPrefs: { language: string; theme?: string } = { language: "en" };

/* ---- Profile Data ---- */

async function loadProfile(): Promise<void> {
  const res = await fetch("/api/users/me", { credentials: "include" });
  if (!res.ok) return;
  const user: UserProfile = await res.json();

  originalUsername = user.username;
  currentUiPrefs = user.ui_prefs;
  document.getElementById("profile_username")!.setAttribute("value", user.username);
  document.getElementById("profile_email")!.setAttribute("value", user.email);
  document.getElementById("profile_role")!.textContent = user.role;
  document.getElementById("profile_created")!.textContent = formatDate(user.user_created_at);
  document.getElementById("profile_last_login")!.textContent = formatDate(user.last_login);
  document.getElementById("profile_display_name")!.textContent = user.username;
  document.getElementById("profile_display_role")!.textContent = user.role;

  const initials = getInitials(user.username);
  document.getElementById("avatar_initials")!.textContent = initials;

  const avatarCircle = document.getElementById("avatar_display")!;
  const avatarRemove = document.getElementById("avatar_remove_btn")!;

  if (user.avatar) {
    const img = document.createElement("img");
    img.src = `/static/${user.avatar}`;
    img.alt = "Avatar";
    avatarCircle.innerHTML = "";
    avatarCircle.appendChild(img);
    avatarRemove.style.display = "flex";
  } else {
    avatarCircle.innerHTML = `<span class="avatar-initials">${initials}</span>`;
    avatarRemove.style.display = "none";
  }

  document.getElementById("company_card")!.style.display = "flex";
}

async function loadCompany(): Promise<void> {
  const res = await fetch("/api/admin/company", { credentials: "include" });
  if (!res.ok) return;
  const company: CompanyProfile = await res.json();

  const details = document.getElementById("company_info")!;
  details.innerHTML = `
    <div class="company-name">${company.company_name}</div>
    <div><span class="company-plan ${company.plan}">${company.plan}</span></div>
    <div class="company-stat">Databases: ${company.databases_count} &middot; Members: ${company.managers_count}</div>
    <div class="company-stat">Tables: ${company.total_tables_count} &middot; Storage: ${company.total_storage_mb} MB</div>
  `;

  const logoImg = document.getElementById("company_logo_display") as HTMLImageElement;
  const logoRemove = document.getElementById("logo_remove_btn")!;
  if (company.logo) {
    logoImg.src = `/static/${company.logo}`;
    logoRemove.style.display = "flex";
  } else {
    logoImg.src = "/static/images/SFA_logo.png";
    logoRemove.style.display = "none";
  }
}

/* ---- Avatar Upload ---- */

async function uploadAvatar(file: File): Promise<void> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch("/api/users/me/avatar", { method: "POST", body: form, credentials: "include" });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Upload failed" }));
    showToast(err.detail || "Upload failed", "error");
    return;
  }
  const user: UserProfile = await res.json();
  const avatarCircle = document.getElementById("avatar_display")!;
  const img = document.createElement("img");
  img.src = `/static/${user.avatar}`;
  img.alt = "Avatar";
  avatarCircle.innerHTML = "";
  avatarCircle.appendChild(img);
  document.getElementById("avatar_remove_btn")!.style.display = "flex";
  showToast("Avatar updated", "success");
}

async function removeAvatar(): Promise<void> {
  const res = await fetch("/api/users/me/avatar", { method: "DELETE", credentials: "include" });
  if (!res.ok) return;
  const user: UserProfile = await res.json();
  const avatarCircle = document.getElementById("avatar_display")!;
  const name = document.getElementById("profile_display_name")!.textContent || "";
  avatarCircle.innerHTML = `<span class="avatar-initials">${getInitials(name)}</span>`;
  document.getElementById("avatar_remove_btn")!.style.display = "none";
  showToast("Avatar removed", "success");
}

/* ---- Logo Upload ---- */

async function uploadLogo(file: File): Promise<void> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch("/api/admin/company/logo", { method: "POST", body: form, credentials: "include" });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Upload failed" }));
    showToast(err.detail || "Upload failed", "error");
    return;
  }
  const company: CompanyProfile = await res.json();
  const logoImg = document.getElementById("company_logo_display") as HTMLImageElement;
  logoImg.src = `/static/${company.logo}`;
  document.getElementById("logo_remove_btn")!.style.display = "flex";
  showToast("Company logo updated", "success");
}

async function removeLogo(): Promise<void> {
  const res = await fetch("/api/admin/company/logo", { method: "DELETE", credentials: "include" });
  if (!res.ok) return;
  const logoImg = document.getElementById("company_logo_display") as HTMLImageElement;
  logoImg.src = "/static/images/SFA_logo.png";
  document.getElementById("logo_remove_btn")!.style.display = "none";
  showToast("Company logo removed", "success");
}

/* ---- Form Handlers ---- */

async function handleProfileSubmit(e: Event): Promise<void> {
  e.preventDefault();
  const username = (document.getElementById("profile_username") as HTMLInputElement).value.trim();

  if (username !== originalUsername) {
    const checkRes = await fetch(`/api/users/check-username?username=${encodeURIComponent(username)}`, { credentials: "include" });
    if (checkRes.ok) {
      const checkData = await checkRes.json();
      if (!checkData.available) {
        showToast("Username is already taken", "error");
        return;
      }
    }
  }

  const res = await fetch("/api/users/me", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username }),
    credentials: "include",
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Update failed" }));
    showToast(err.detail || "Update failed", "error");
    return;
  }

  const updated: UserProfile = await res.json();
  document.getElementById("profile_display_name")!.textContent = updated.username;
  const navUser = document.getElementById("username_tag");
  if (navUser) navUser.textContent = updated.username;

  const stored = localStorage.getItem("user");
  if (stored) {
    const parsed = JSON.parse(stored);
    parsed.user.username = updated.username;
    parsed.user.email = updated.email;
    localStorage.setItem("user", JSON.stringify(parsed));
  }

  showToast("Profile updated", "success");
}

async function handlePasswordSubmit(e: Event): Promise<void> {
  e.preventDefault();
  const current = (document.getElementById("current_password") as HTMLInputElement).value;
  const newPass = (document.getElementById("new_password") as HTMLInputElement).value;
  const confirm = (document.getElementById("confirm_password") as HTMLInputElement).value;

  if (newPass !== confirm) {
    showToast("Passwords do not match", "error");
    return;
  }

  const res = await fetch("/api/auth/change-password", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ current_password: current, new_password: newPass }),
    credentials: "include",
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Password change failed" }));
    showToast(err.detail || "Password change failed", "error");
    return;
  }

  (document.getElementById("password_form") as HTMLFormElement).reset();
  showToast("Password changed", "success");
}

/* ---- Init ---- */

async function init(): Promise<void> {
  await Promise.all([loadProfile(), loadCompany()]);

  document.getElementById("profile_form")!.addEventListener("submit", handleProfileSubmit);
  document.getElementById("password_form")!.addEventListener("submit", handlePasswordSubmit);

  const usernameInput = document.getElementById("profile_username") as HTMLInputElement;
  usernameInput.addEventListener("blur", async () => {
    const val = usernameInput.value.trim();
    if (val && val !== originalUsername) {
      const checkRes = await fetch(`/api/users/check-username?username=${encodeURIComponent(val)}`, { credentials: "include" });
      if (checkRes.ok) {
        const data = await checkRes.json();
        if (!data.available) {
          showToast("Username is already taken", "error");
        }
      }
    }
  });

  document.getElementById("avatar_input")!.addEventListener("change", (e) => {
    const file = (e.target as HTMLInputElement).files?.[0];
    if (file) uploadAvatar(file);
  });

  document.getElementById("avatar_remove_btn")!.addEventListener("click", removeAvatar);

  document.getElementById("logo_input")!.addEventListener("change", (e) => {
    const file = (e.target as HTMLInputElement).files?.[0];
    if (file) uploadLogo(file);
  });

  document.getElementById("logo_remove_btn")!.addEventListener("click", removeLogo);

  const canManageLogo = !isManager();
  if (!canManageLogo) {
    const logoLabel = document.getElementById("logo_input_label") as HTMLElement | null;
    if (logoLabel) logoLabel.style.display = "none";
    document.getElementById("logo_remove_btn")!.style.display = "none";
  }

  renderThemeOptions();
}

function renderThemeOptions(): void {
  const currentTheme = localStorage.getItem("sfa-theme") || "auto";
  const container = document.getElementById("theme_options");
  if (!container) return;
  const themes = [
    { value: "dark", label: "Dark", icon: "\u{1F319}" },
    { value: "light", label: "Light", icon: "\u2600\uFE0F" },
    { value: "auto", label: "Auto", icon: "\u{1F4BB}" },
  ];
  container.innerHTML = themes.map((t) => `
    <button class="theme-option${currentTheme === t.value ? " active" : ""}" data-theme="${t.value}">
      <span class="theme-option-icon">${t.icon}</span>
      ${t.label}
    </button>
  `).join("");
  container.querySelectorAll(".theme-option").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const theme = (btn as HTMLElement).dataset.theme!;
      localStorage.setItem("sfa-theme", theme);
      applyTheme();
      container.querySelectorAll(".theme-option").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const mergedPrefs = { ...currentUiPrefs, theme };
      const res = await fetch("/api/users/me", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ui_prefs: mergedPrefs }),
        credentials: "include",
      });
      if (res.ok) {
        const updated: UserProfile = await res.json();
        currentUiPrefs = updated.ui_prefs;
      } else {
        showToast("Failed to save theme preference", "error");
      }
    });
  });
}

init();
