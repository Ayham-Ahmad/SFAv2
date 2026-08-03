import { applyTheme, fetchJSON, getCsrfToken, type User } from "./base.js";

interface UserLoginDetails {
  username: string;
  password: string;
}

interface UserSignUpDetails {
  username: string;
  email: string;
  password: string;
  company_name: string;
}

interface ReturnedUserDetails {
  session_id: number;
  user: User;
}

const loginForm = document.querySelector<HTMLFormElement>("#login_body");

loginForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  await login();
});

const signUpForm = document.querySelector<HTMLFormElement>("#sign_up_body");

signUpForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  await signUp();
});

const loginTab = document.querySelector<HTMLDivElement>(".login");
const signupTab = document.querySelector<HTMLDivElement>(".sign-up");

// M28: keyboard-accessible tabs — arrow keys move focus between tabs,
// Enter/Space activate the focused tab (WAI-ARIA tabs pattern).
function activateTab(tab: "login" | "signup"): void {
  if (tab === "login") {
    loginCard();
    loginTab?.setAttribute("aria-selected", "true");
    loginTab?.setAttribute("tabindex", "0");
    signupTab?.setAttribute("aria-selected", "false");
    signupTab?.setAttribute("tabindex", "-1");
  } else {
    signUpCard();
    signupTab?.setAttribute("aria-selected", "true");
    signupTab?.setAttribute("tabindex", "0");
    loginTab?.setAttribute("aria-selected", "false");
    loginTab?.setAttribute("tabindex", "-1");
  }
}

function onTabKeydown(e: KeyboardEvent): void {
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    e.preventDefault();
    const active = loginTab?.getAttribute("aria-selected") === "true" ? "signup" : "login";
    activateTab(active);
    (active === "login" ? loginTab : signupTab)?.focus();
  } else if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    const isLogin = loginTab?.getAttribute("aria-selected") === "true";
    activateTab(isLogin ? "login" : "signup");
  }
}

loginTab?.addEventListener("click", () => activateTab("login"));
signupTab?.addEventListener("click", () => activateTab("signup"));
loginTab?.addEventListener("keydown", onTabKeydown);
signupTab?.addEventListener("keydown", onTabKeydown);

async function login(): Promise<void> {
  const usernameInput =
    document.querySelector<HTMLInputElement>("#login_username");
  const passwordInput =
    document.querySelector<HTMLInputElement>("#login_password");

  const user: UserLoginDetails = {
    username: usernameInput?.value || "",
    password: passwordInput?.value || "",
  };

  const formData = new URLSearchParams();

  formData.append("username", user.username);
  formData.append("password", user.password);

  try {
    const data: ReturnedUserDetails = await fetchJSON<ReturnedUserDetails>("/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: formData,
      toastErrors: false,
    });

    localStorage.setItem("user", JSON.stringify(data));

    const theme = data.user.ui_prefs?.theme || "auto";
    localStorage.setItem("sfa-theme", theme);
    applyTheme();

    const errorElement = document.getElementById("error_message");
    if (errorElement) errorElement.className = "hidden-message";

    if (data.user.role === "superadmin" || data.user.role === "admin") {
      fetch("/api/tents/check-all", { method: "POST", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } }).catch(() => {});
    }

    if (data.user.role === "superadmin") {
      window.location.href = "/super-admin/dashboard";
    } else if (data.user.role === "admin") {
      window.location.href = "/admin/settings";
    } else if (data.user.role === "manager") {
      window.location.href = "/analytics";
    }
  } catch (e) {
    const errorElement = document.getElementById("error_message");

    if (errorElement != null) {
      errorElement.textContent = (e as Error).message;
      errorElement.className = "error-visible";
    }
  }
}

async function signUp(): Promise<void> {
  const usernameInput =
    document.querySelector<HTMLInputElement>("#signup_username");
  const emailInput = document.querySelector<HTMLInputElement>("#signup_email");
  const passwordInput =
    document.querySelector<HTMLInputElement>("#signup_password");
  const companyInput =
    document.querySelector<HTMLInputElement>("#company_name");

  const user: UserSignUpDetails = {
    username: usernameInput?.value || "",
    email: emailInput?.value || "",
    password: passwordInput?.value || "",
    company_name: companyInput?.value || "",
  };

  try {
    await fetchJSON("/api/auth/register", {
      method: "POST",
      body: user,
      toastErrors: false,
    });

    const message = document.getElementById("error_message");

    if (message != null) {
      message.textContent =
        "Your Company is Registered Successfully, You can login now!";
      message.className = "success-visible";
    }
  } catch (e) {
    const errorElement = document.getElementById("error_message");

    if (errorElement != null) {
      errorElement.textContent = (e as Error).message;
      errorElement.className = "error-visible";
    }
  }
}

function loginCard(): void {
  const errorElement = document.getElementById("error_message");
  if (errorElement) errorElement.className = "hidden-message";

  const signUp = document.getElementById("sign_up_body");
  const login = document.getElementById("login_body");

  if (signUp instanceof HTMLElement) {
    signUp.style.display = "none";
  }

  if (login instanceof HTMLElement) {
    login.style.display = "block";
  }
}

function signUpCard(): void {
  const errorElement = document.getElementById("error_message");
  if (errorElement) errorElement.className = "hidden-message";

  const signUp = document.getElementById("sign_up_body");
  const login = document.getElementById("login_body");

  if (login instanceof HTMLElement) {
    login.style.display = "none";
  }

  if (signUp instanceof HTMLElement) {
    signUp.style.display = "block";
  }
}
