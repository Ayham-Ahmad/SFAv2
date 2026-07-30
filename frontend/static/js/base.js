function applyTheme() {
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
        }
        catch { /* stay auto */ }
    }
    else {
        const savedTheme = localStorage.getItem("sfa-theme");
        if (savedTheme) {
            theme = savedTheme;
        }
        else {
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
        }
        catch { /* ignore */ }
    }
});
async function initializeNav() {
    const navBody = document.querySelector("#dynamic_nav");
    if (!navBody)
        return;
    const response = await fetch("/role");
    if (!response.ok)
        return;
    const data = await response.json();
    const role = data.role;
    const partialMap = {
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
    const usernameElement = document.querySelector("#username_tag");
    if (usernameElement) {
        usernameElement.textContent = data.user.username;
    }
    const linkElement = document.querySelector("#home_link");
    if (linkElement) {
        let link = "none";
        if (data.user.role === "superadmin") {
            link = "/super-admin/dashboard";
        }
        else if (data.user.role === "admin") {
            link = "/admin/settings";
        }
        else if (data.user.role === "manager") {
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
export function showToast(message, type) {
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
export function confirmDoubleAction(message, onConfirm, label = "Delete") {
    const modal = document.getElementById("global_confirm_modal");
    const msgEl = document.getElementById("confirm_message");
    const cancelBtn = document.getElementById("confirm_cancel_btn");
    const actionBtn = document.getElementById("confirm_action_btn");
    if (!modal || !msgEl || !cancelBtn || !actionBtn)
        return;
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
        }
        else if (clickCount === 2) {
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
window.showToast = showToast;
window.confirmDoubleAction = confirmDoubleAction;
export function requireAuth(response) {
    if (response.status === 401) {
        localStorage.removeItem("user");
        window.location.href = "/login";
        return false;
    }
    return true;
}
window.requireAuth = requireAuth;
export function escapeHtml(s) {
    const d = document.createElement("div");
    d.textContent = s;
    return d.innerHTML;
}
export function getInitials(name) {
    return name
        .split(/[\s_]+/)
        .map((w) => w[0])
        .join("")
        .toUpperCase()
        .slice(0, 2);
}
export function resolveTheme(theme) {
    if (theme === "auto") {
        return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    }
    return theme;
}
export async function loadCompanyProfile() {
    try {
        const res = await fetch("/api/admin/company", { credentials: "include" });
        if (!res.ok)
            return null;
        return await res.json();
    }
    catch {
        return null;
    }
}
const isLoginPage = window.location.pathname === "/login";
if (!isLoginPage && !localStorage.getItem("user")) {
    window.location.href = "/login";
}
