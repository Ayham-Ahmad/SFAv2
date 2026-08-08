import { fetchJSON } from "./base.js";

const token = new URLSearchParams(window.location.search).get("token") || "";

const form = document.querySelector<HTMLFormElement>("#reset_password_form");

function showMessage(text: string, className: string): void {
  const el = document.getElementById("error_message");
  if (!el) return;
  el.textContent = text;
  el.className = className;
}

if (!token) {
  showMessage(
    "This password reset link is invalid or expired. Please request a new one.",
    "error-visible",
  );
  form
    ?.querySelectorAll<HTMLInputElement | HTMLButtonElement>("input, button")
    .forEach((el) => {
      el.disabled = true;
    });
} else {
  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    await resetPassword();
  });
}

async function resetPassword(): Promise<void> {
  const passwordInput = document.querySelector<HTMLInputElement>("#reset_password");
  const confirmInput = document.querySelector<HTMLInputElement>("#reset_confirm");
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

  const submitBtn = form?.querySelector<HTMLButtonElement>("button[type='submit']");
  if (submitBtn) submitBtn.disabled = true;

  try {
    const data = await fetchJSON<{ success: boolean; message: string }>(
      "/api/auth/reset-password",
      { method: "POST", body: { token, new_password: password }, toastErrors: false },
    );
    showMessage(data.message || "Password reset successfully. You can now log in.", "success-visible");
    form?.reset();
  } catch (e) {
    showMessage((e as Error).message, "error-visible");
  } finally {
    if (submitBtn) submitBtn.disabled = false;
  }
}
