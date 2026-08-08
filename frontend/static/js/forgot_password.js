import { fetchJSON } from "./base.js";
const form = document.querySelector("#forgot_password_form");
form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    await sendResetLink();
});
async function sendResetLink() {
    const emailInput = document.querySelector("#forgot_email");
    const email = emailInput?.value.trim() || "";
    if (!email)
        return;
    const submitBtn = form?.querySelector("button[type='submit']");
    if (submitBtn)
        submitBtn.disabled = true;
    try {
        const data = await fetchJSON("/api/auth/forgot-password", { method: "POST", body: { email }, toastErrors: false });
        showMessage(data.message || "If that email is registered, a reset link has been sent.", "success-visible");
    }
    catch (e) {
        showMessage(e.message, "error-visible");
    }
    finally {
        if (submitBtn)
            submitBtn.disabled = false;
    }
}
function showMessage(text, className) {
    const el = document.getElementById("error_message");
    if (!el)
        return;
    el.textContent = text;
    el.className = className;
}
