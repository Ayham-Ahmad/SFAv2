import { showToast, getInitials, applyTheme, escapeHtml, fetchJSON, getCsrfToken, fetchCompany, formatDateCell } from "./base.js";
function isManager() {
    const stored = localStorage.getItem("user");
    if (!stored)
        return false;
    try {
        return JSON.parse(stored).user?.role === "manager";
    }
    catch {
        return false;
    }
}
let originalUsername = "";
let currentUiPrefs = { language: "en" };
/* ---- Profile Data ---- */
async function loadProfile() {
    let user;
    try {
        user = await fetchJSON("/api/users/me");
    }
    catch {
        return;
    }
    originalUsername = user.username;
    currentUiPrefs = user.ui_prefs;
    document.getElementById("profile_username").setAttribute("value", user.username);
    document.getElementById("profile_email").setAttribute("value", user.email);
    document.getElementById("profile_role").textContent = user.role;
    document.getElementById("profile_created").innerHTML = formatDateCell(user.user_created_at);
    document.getElementById("profile_last_login").innerHTML = formatDateCell(user.last_login);
    document.getElementById("profile_display_name").textContent = user.username;
    document.getElementById("profile_display_role").textContent = user.role;
    const initials = getInitials(user.username);
    document.getElementById("avatar_initials").textContent = initials;
    const avatarCircle = document.getElementById("avatar_display");
    const avatarRemove = document.getElementById("avatar_remove_btn");
    if (user.avatar) {
        const img = document.createElement("img");
        img.src = `/static/${user.avatar}`;
        img.alt = "Avatar";
        avatarCircle.innerHTML = "";
        avatarCircle.appendChild(img);
        avatarRemove.style.display = "flex";
    }
    else {
        const span = document.createElement("span");
        span.className = "avatar-initials";
        span.textContent = initials;
        avatarCircle.innerHTML = "";
        avatarCircle.appendChild(span);
        avatarRemove.style.display = "none";
    }
    document.getElementById("company_card").style.display = "flex";
}
async function loadCompany() {
    const company = await fetchCompany();
    if (!company)
        return;
    const details = document.getElementById("company_info");
    details.innerHTML = `
    <div class="company-name">${escapeHtml(company.company_name)}</div>
    <div><span class="company-plan plan-badge ${escapeHtml(company.plan)}">${escapeHtml(company.plan)}</span></div>
    <div class="company-stat">Databases: ${company.databases_count} &middot; Members: ${company.managers_count}</div>
    <div class="company-stat">Tables: ${company.total_tables_count} &middot; Storage: ${company.total_storage_mb} MB</div>
  `;
    const logoImg = document.getElementById("company_logo_display");
    const logoRemove = document.getElementById("logo_remove_btn");
    if (company.logo) {
        logoImg.src = `/static/${company.logo}`;
        logoRemove.style.display = "flex";
    }
    else {
        logoImg.src = "/static/images/SFA_logo.png";
        logoRemove.style.display = "none";
    }
}
/* ---- Avatar Upload ---- */
async function uploadAvatar(file) {
    const form = new FormData();
    form.append("file", file);
    let user;
    try {
        user = await fetchJSON("/api/users/me/avatar", { method: "POST", body: form, toastErrors: false });
    }
    catch (e) {
        showToast(e.message, "error");
        return;
    }
    const avatarCircle = document.getElementById("avatar_display");
    const img = document.createElement("img");
    img.src = `/static/${user.avatar}`;
    img.alt = "Avatar";
    avatarCircle.innerHTML = "";
    avatarCircle.appendChild(img);
    document.getElementById("avatar_remove_btn").style.display = "flex";
    showToast("Avatar updated", "success");
}
async function removeAvatar() {
    let user;
    try {
        user = await fetchJSON("/api/users/me/avatar", { method: "DELETE" });
    }
    catch {
        return;
    }
    const avatarCircle = document.getElementById("avatar_display");
    const name = document.getElementById("profile_display_name").textContent || "";
    const span = document.createElement("span");
    span.className = "avatar-initials";
    span.textContent = getInitials(name);
    avatarCircle.innerHTML = "";
    avatarCircle.appendChild(span);
    document.getElementById("avatar_remove_btn").style.display = "none";
    showToast("Avatar removed", "success");
}
/* ---- Logo Upload ---- */
async function uploadLogo(file) {
    const form = new FormData();
    form.append("file", file);
    let company;
    try {
        company = await fetchJSON("/api/admin/company/logo", { method: "POST", body: form, toastErrors: false });
    }
    catch (e) {
        showToast(e.message, "error");
        return;
    }
    const logoImg = document.getElementById("company_logo_display");
    logoImg.src = `/static/${company.logo}`;
    document.getElementById("logo_remove_btn").style.display = "flex";
    showToast("Company logo updated", "success");
}
async function removeLogo() {
    const res = await fetch("/api/admin/company/logo", { method: "DELETE", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } });
    if (!res.ok)
        return;
    const logoImg = document.getElementById("company_logo_display");
    logoImg.src = "/static/images/SFA_logo.png";
    document.getElementById("logo_remove_btn").style.display = "none";
    showToast("Company logo removed", "success");
}
/* ---- Form Handlers ---- */
async function handleProfileSubmit(e) {
    e.preventDefault();
    const username = document.getElementById("profile_username").value.trim();
    if (username !== originalUsername) {
        try {
            const checkData = await fetchJSON(`/api/users/check-username?username=${encodeURIComponent(username)}`, { toastErrors: false });
            if (!checkData.available) {
                showToast("Username is already taken", "error");
                return;
            }
        }
        catch { }
    }
    let updated;
    try {
        updated = await fetchJSON("/api/users/me", {
            method: "PATCH",
            body: { username },
            toastErrors: false,
        });
    }
    catch (e) {
        showToast(e.message, "error");
        return;
    }
    document.getElementById("profile_display_name").textContent = updated.username;
    const navUser = document.getElementById("username_tag");
    if (navUser)
        navUser.textContent = updated.username;
    const stored = localStorage.getItem("user");
    if (stored) {
        try {
            const parsed = JSON.parse(stored);
            parsed.user.username = updated.username;
            parsed.user.email = updated.email;
            localStorage.setItem("user", JSON.stringify(parsed));
        }
        catch (e) {
            console.warn("profile: ignoring corrupt stored user", e);
        }
    }
    showToast("Profile updated", "success");
}
async function handleContactSubmit(e) {
    e.preventDefault();
    const category = document.getElementById("contact_category").value;
    const subject = document.getElementById("contact_subject").value.trim();
    const message = document.getElementById("contact_message").value.trim();
    if (!category || !subject || !message) {
        showToast("Please fill in all contact fields", "error");
        return;
    }
    try {
        await fetchJSON("/api/contact", {
            method: "POST",
            body: { category, subject, message },
            toastErrors: false,
        });
    }
    catch (err) {
        showToast(err.message, "error");
        return;
    }
    document.getElementById("contact_form").reset();
    showToast("Message sent successfully. Our team will contact you ASAP.", "success");
}
async function handlePasswordSubmit(e) {
    e.preventDefault();
    const current = document.getElementById("current_password").value;
    const newPass = document.getElementById("new_password").value;
    const confirm = document.getElementById("confirm_password").value;
    if (newPass !== confirm) {
        showToast("Passwords do not match", "error");
        return;
    }
    try {
        await fetchJSON("/api/auth/change-password", {
            method: "POST",
            body: { current_password: current, new_password: newPass },
            toastErrors: false,
        });
    }
    catch (e) {
        showToast(e.message, "error");
        return;
    }
    document.getElementById("password_form").reset();
    showToast("Password changed", "success");
}
/* ---- Init ---- */
async function init() {
    await Promise.all([loadProfile(), loadCompany()]);
    document.getElementById("profile_form").addEventListener("submit", handleProfileSubmit);
    document.getElementById("password_form").addEventListener("submit", handlePasswordSubmit);
    document.getElementById("contact_form").addEventListener("submit", handleContactSubmit);
    const usernameInput = document.getElementById("profile_username");
    usernameInput.addEventListener("blur", async () => {
        const val = usernameInput.value.trim();
        if (val && val !== originalUsername) {
            try {
                const data = await fetchJSON(`/api/users/check-username?username=${encodeURIComponent(val)}`, { toastErrors: false });
                if (!data.available) {
                    showToast("Username is already taken", "error");
                }
            }
            catch { }
        }
    });
    document.getElementById("avatar_input").addEventListener("change", (e) => {
        const file = e.target.files?.[0];
        if (file)
            uploadAvatar(file);
    });
    document.getElementById("avatar_remove_btn").addEventListener("click", removeAvatar);
    document.getElementById("logo_input").addEventListener("change", (e) => {
        const file = e.target.files?.[0];
        if (file)
            uploadLogo(file);
    });
    document.getElementById("logo_remove_btn").addEventListener("click", removeLogo);
    const canManageLogo = !isManager();
    if (!canManageLogo) {
        const logoLabel = document.getElementById("logo_input_label");
        if (logoLabel)
            logoLabel.style.display = "none";
        document.getElementById("logo_remove_btn").style.display = "none";
    }
    renderThemeOptions();
}
function renderThemeOptions() {
    const currentTheme = localStorage.getItem("sfa-theme") || "auto";
    const container = document.getElementById("theme_options");
    if (!container)
        return;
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
            const theme = btn.dataset.theme;
            localStorage.setItem("sfa-theme", theme);
            applyTheme();
            container.querySelectorAll(".theme-option").forEach((b) => b.classList.remove("active"));
            btn.classList.add("active");
            const mergedPrefs = { ...currentUiPrefs, theme };
            try {
                const updated = await fetchJSON("/api/users/me", {
                    method: "PATCH",
                    body: { ui_prefs: mergedPrefs },
                    toastErrors: false,
                });
                currentUiPrefs = updated.ui_prefs;
            }
            catch (e) {
                showToast(e.message, "error");
            }
        });
    });
}
init();
