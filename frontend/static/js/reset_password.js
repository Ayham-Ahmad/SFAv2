import { fetchJSON } from "./base.js";
const token = new URLSearchParams(window.location.search).get("token") || "";
const form = document.querySelector("#reset_password_form");
function showMessage(text, className) {
    const el = document.getElementById("error_message");
    if (!el)
        return;
    el.textContent = text;
    el.className = className;
}
if (!token) {
    showMessage("This password reset link is invalid or expired. Please request a new one.", "error-visible");
    form
        ?.querySelectorAll("input, button")
        .forEach((el) => {
        el.disabled = true;
    });
}
else {
    form?.addEventListener("submit", async (event) => {
        event.preventDefault();
        await resetPassword();
    });
}
async function resetPassword() {
    const passwordInput = document.querySelector("#reset_password");
    const confirmInput = document.querySelector("#reset_confirm");
    const password = passwordInput?.value || "";
    const confirm = confirmInput?.value || "";
    if (password.length < 8) {
        showMessage("Password must be at least 8 characters.", "error-visible");
        return;
    }
    if (password !== confirm) {
        showMessage("Passwords do not match.", "error-visible");
        return;
    }
    const submitBtn = form?.querySelector("button[type='submit']");
    if (submitBtn)
        submitBtn.disabled = true;
    try {
        const data = await fetchJSON("/api/auth/reset-password", { method: "POST", body: { token, new_password: password }, toastErrors: false });
        showMessage(data.message || "Password reset successfully. You can now log in.", "success-visible");
        form?.reset();
    }
    catch (e) {
        showMessage(e.message, "error-visible");
    }
    finally {
        if (submitBtn)
            submitBtn.disabled = false;
    }
}
