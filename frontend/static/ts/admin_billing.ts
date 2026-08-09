import { showToast, fetchJSON, fetchCompany } from "./base.js";
import type { CompanyOut } from "./types.js";

// ── State ─────────────────────────────────────────────────────────────────────

let currentPlan = "free";
let isYearly = false;

interface PlanCatalogItem {
  name: string;
  limits: { dbs: number; managers: number; tables: number; storage_mb: number };
  price_monthly: number;
  price_yearly: number;
}

const PLAN_ORDER = ["free", "pro", "ultra"];

// Plan catalog (limits + pricing) fetched from /api/admin/plans — the backend
// is the single source of truth. Empty until loaded; the static lists/prices
// in billing.html stay visible as a fallback if the fetch fails.
let planCatalog: PlanCatalogItem[] = [];

renderBilling();
loadCompany();
loadPlans();

async function loadCompany(): Promise<void> {
  const data = await fetchCompany<CompanyOut>();
  if (!data) {
    showToast("Failed to load billing details.", "error");
    return;
  }
  currentPlan = data.plan;
  renderBilling();
}

async function loadPlans(): Promise<void> {
  try {
    const data = await fetchJSON<{ plans: PlanCatalogItem[] }>("/api/admin/plans", { toastErrors: false });
    if (data?.plans?.length) {
      planCatalog = data.plans;
      renderFeatures();
      updatePrices();
    }
  } catch {
    // Keep the template's static feature lists/prices as a fallback.
    showToast("Failed to load plan details.", "error");
  }
}

function catalogFor(plan: string): PlanCatalogItem | undefined {
  return planCatalog.find((p) => p.name === plan);
}

function formatStorage(mb: number): string {
  if (mb >= 1000) {
    const gb = mb / 1000;
    const rounded = Math.round(gb * 10) / 10;
    return `${Number.isInteger(rounded) ? rounded.toFixed(0) : rounded.toFixed(1)} GB`;
  }
  return `${mb} MB`;
}

function renderFeatures(): void {
  for (const item of planCatalog) {
    const ul = document.getElementById(`billing_features_${item.name}`);
    if (!ul) continue;
    const l = item.limits;
    const plural = (n: number, word: string): string => `${n} ${word}${n === 1 ? "" : "s"}`;
    const items = [
      plural(l.dbs, "Database"),
      plural(l.managers, "Manager"),
      plural(l.tables, "Table"),
      formatStorage(l.storage_mb),
    ];
    ul.innerHTML = items.map((t) => `<li>${t}</li>`).join("");
  }
}

// ── Render ────────────────────────────────────────────────────────────────────

function renderBilling(): void {
  const planEl = document.getElementById("billing_current_plan");
  if (planEl) {
    planEl.textContent = currentPlan;
    planEl.className = `billing-current-plan plan-badge ${currentPlan}`;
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

    const isCurrent = targetIdx === currentIdx;
    const isUpgrade = action === "upgrade" && targetIdx > currentIdx;
    const isDowngrade = action === "downgrade" && targetIdx < currentIdx;

    if (isCurrent || (!isUpgrade && !isDowngrade)) {
      btn.style.display = "none";
    } else {
      btn.style.display = "";
      btn.disabled = false;
      btn.textContent = isUpgrade ? "Upgrade" : "Downgrade";
    }
  });

  document.querySelectorAll<HTMLDivElement>(".billing-card").forEach((card) => {
    const plan = card.getAttribute("data-plan");
    card.classList.toggle("current", plan === currentPlan);
  });

  updatePrices();
}

function updatePrices(): void {
  const pro = catalogFor("pro");
  const ultra = catalogFor("ultra");
  const proPrice = document.getElementById("pro_price");
  const ultraPrice = document.getElementById("ultra_price");

  if (pro && proPrice) proPrice.textContent = priceLabel(pro, isYearly);
  if (ultra && ultraPrice) ultraPrice.textContent = priceLabel(ultra, isYearly);

  // F-L11: show the exact monthly equivalent (2dp) so 12× displayed ≠ shortchange the total.
  updateSaveBadge(pro, ultra);
}

function priceLabel(item: PlanCatalogItem, yearly: boolean): string {
  const amount = yearly ? item.price_yearly : item.price_monthly;
  return `$${yearly ? (amount / 12).toFixed(2) : amount}`;
}

function updateSaveBadge(pro?: PlanCatalogItem, ultra?: PlanCatalogItem): void {
  const badge = document.getElementById("billing_save_badge");
  const candidate = pro || ultra;
  if (!badge || !candidate || candidate.price_monthly <= 0 || candidate.price_yearly <= 0) return;
  const percent = Math.round(100 - (candidate.price_yearly / (candidate.price_monthly * 12)) * 100);
  badge.textContent = `Save ${percent}%`;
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
  try {
    await fetchJSON("/api/admin/company/plan", { method: "PATCH", body: { plan: newPlan }, toastErrors: false });
    currentPlan = newPlan;
    renderBilling();
    showToast(`Plan changed to ${newPlan.charAt(0).toUpperCase() + newPlan.slice(1)}.`, "success");
  } catch (e) {
    showToast((e as Error).message, "error");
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
