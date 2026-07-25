import { showToast } from "./base.js";

// ── Interfaces ────────────────────────────────────────────────────────────────

interface CompanyOut {
  company_id: number;
  company_name: string;
  plan: string;
}

// ── State ─────────────────────────────────────────────────────────────────────

let currentPlan = "free";
let isYearly = false;

const PRICES: Record<string, { monthly: number; yearly: number }> = {
  pro: { monthly: 29, yearly: 278 },
  ultra: { monthly: 99, yearly: 950 },
};

const PLAN_ORDER = ["free", "pro", "ultra"];

// ── Init ──────────────────────────────────────────────────────────────────────

loadCompany();

async function loadCompany(): Promise<void> {
  const res = await fetch("/api/admin/company", { credentials: "include" });
  if (!res.ok) {
    showToast("Failed to load billing info.", "error");
    return;
  }

  const data: CompanyOut = await res.json();
  currentPlan = data.plan;
  renderBilling();
}

// ── Render ────────────────────────────────────────────────────────────────────

function renderBilling(): void {
  const planEl = document.getElementById("billing_current_plan");
  if (planEl) {
    planEl.textContent = currentPlan;
    planEl.className = `billing-current-plan ${currentPlan}`;
  }

  const cancelSection = document.getElementById("cancel_section");
  if (cancelSection) {
    cancelSection.classList.toggle("hidden", currentPlan === "free");
  }

  document.querySelectorAll<HTMLButtonElement>(".billing-btn").forEach((btn) => {
    const action = btn.getAttribute("data-action")!;
    const target = btn.getAttribute("data-target")!;
    const targetIdx = PLAN_ORDER.indexOf(target);
    const currentIdx = PLAN_ORDER.indexOf(currentPlan);

    if (action === "upgrade") {
      btn.disabled = targetIdx <= currentIdx;
      btn.textContent = targetIdx <= currentIdx ? "Current Plan" : "Upgrade";
    } else if (action === "downgrade") {
      btn.disabled = targetIdx >= currentIdx;
      btn.textContent = targetIdx >= currentIdx ? "Current Plan" : "Downgrade";
    }
  });

  document.querySelectorAll<HTMLDivElement>(".billing-card").forEach((card) => {
    const plan = card.getAttribute("data-plan");
    card.classList.toggle("current", plan === currentPlan);
  });

  updatePrices();
}

function updatePrices(): void {
  const proPrice = document.getElementById("pro_price");
  const ultraPrice = document.getElementById("ultra_price");

  if (proPrice) proPrice.textContent = `$${isYearly ? Math.round(PRICES.pro.yearly / 12) : PRICES.pro.monthly}`;
  if (ultraPrice) ultraPrice.textContent = `$${isYearly ? Math.round(PRICES.ultra.yearly / 12) : PRICES.ultra.monthly}`;
}

// ── Toggle ────────────────────────────────────────────────────────────────────

const toggle = document.getElementById("billing_toggle");
const monthlyLabel = document.getElementById("billing_period_label");
const yearlyLabel = document.getElementById("billing_yearly_label");

toggle?.addEventListener("click", () => {
  isYearly = !isYearly;
  toggle.classList.toggle("active", isYearly);
  monthlyLabel?.classList.toggle("active", !isYearly);
  yearlyLabel?.classList.toggle("active", isYearly);
  updatePrices();
});

// ── Plan buttons ──────────────────────────────────────────────────────────────

document.querySelectorAll<HTMLButtonElement>(".billing-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const action = btn.getAttribute("data-action")!;
    const target = btn.getAttribute("data-target")!;
    if (btn.disabled) return;

    const label = target.charAt(0).toUpperCase() + target.slice(1);
    let msg: string;
    if (action === "upgrade") msg = `Upgrade your plan to ${label}?`;
    else msg = `Downgrade your plan to ${label}? Some features may become unavailable.`;

    showConfirm(msg, () => changePlan(target));
  });
});

// ── Cancel subscription ──────────────────────────────────────────────────────

const cancelBtn = document.getElementById("cancel_btn");
cancelBtn?.addEventListener("click", () => {
  showConfirm(
    "Cancel your subscription? This will downgrade you to the Free plan.",
    () => changePlan("free")
  );
});

// ── API ───────────────────────────────────────────────────────────────────────

async function changePlan(newPlan: string): Promise<void> {
  const res = await fetch("/api/admin/company", {
    method: "PATCH",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ plan: newPlan }),
  });

  if (res.ok) {
    currentPlan = newPlan;
    renderBilling();
    showToast(`Plan changed to ${newPlan.charAt(0).toUpperCase() + newPlan.slice(1)}.`, "success");
  } else {
    const data = await res.json();
    showToast(data.detail || "Failed to change plan.", "error");
  }
}

// ── Confirm modal ─────────────────────────────────────────────────────────────

function showConfirm(msg: string, onYes: () => void): void {
  const modal = document.getElementById("confirm_modal");
  const text = document.getElementById("confirm_text");
  const yesBtn = document.getElementById("confirm_yes");
  const noBtn = document.getElementById("confirm_no");

  if (!modal || !text || !yesBtn || !noBtn) return;

  text.textContent = msg;
  modal.classList.add("active");

  const cleanup = () => modal.classList.remove("active");

  noBtn.onclick = cleanup;
  yesBtn.onclick = () => {
    cleanup();
    onYes();
  };
  modal.onclick = (e) => {
    if (e.target === modal) cleanup();
  };
}
