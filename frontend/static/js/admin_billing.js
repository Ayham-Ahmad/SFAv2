import { showToast, fetchJSON, fetchCompany } from "./base.js";
// ── State ─────────────────────────────────────────────────────────────────────
let currentPlan = "free";
let isYearly = false;
const PRICES = {
    pro: { monthly: 29, yearly: 278 },
    ultra: { monthly: 99, yearly: 950 },
};
const PLAN_ORDER = ["free", "pro", "ultra"];
renderBilling();
loadCompany();
async function loadCompany() {
    const data = await fetchCompany();
    if (!data) {
        showToast("Failed to load billing details.", "error");
        return;
    }
    currentPlan = data.plan;
    renderBilling();
}
// ── Render ────────────────────────────────────────────────────────────────────
function renderBilling() {
    const planEl = document.getElementById("billing_current_plan");
    if (planEl) {
        planEl.textContent = currentPlan;
        planEl.className = `billing-current-plan plan-badge ${currentPlan}`;
    }
    const cancelSection = document.getElementById("cancel_section");
    if (cancelSection) {
        cancelSection.classList.toggle("hidden", currentPlan === "free");
    }
    document.querySelectorAll(".billing-btn").forEach((btn) => {
        const action = btn.getAttribute("data-action");
        const target = btn.getAttribute("data-target");
        const targetIdx = PLAN_ORDER.indexOf(target);
        const currentIdx = PLAN_ORDER.indexOf(currentPlan);
        const isCurrent = targetIdx === currentIdx;
        const isUpgrade = action === "upgrade" && targetIdx > currentIdx;
        const isDowngrade = action === "downgrade" && targetIdx < currentIdx;
        if (isCurrent || (!isUpgrade && !isDowngrade)) {
            btn.style.display = "none";
        }
        else {
            btn.style.display = "";
            btn.disabled = false;
            btn.textContent = isUpgrade ? "Upgrade" : "Downgrade";
        }
    });
    document.querySelectorAll(".billing-card").forEach((card) => {
        const plan = card.getAttribute("data-plan");
        card.classList.toggle("current", plan === currentPlan);
    });
    updatePrices();
}
function updatePrices() {
    const proPrice = document.getElementById("pro_price");
    const ultraPrice = document.getElementById("ultra_price");
    // F-L11: show the exact monthly equivalent (2dp) so 12× displayed ≠ shortchange the total.
    if (proPrice)
        proPrice.textContent = `$${isYearly ? (PRICES.pro.yearly / 12).toFixed(2) : PRICES.pro.monthly}`;
    if (ultraPrice)
        ultraPrice.textContent = `$${isYearly ? (PRICES.ultra.yearly / 12).toFixed(2) : PRICES.ultra.monthly}`;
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
document.querySelectorAll(".billing-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
        const action = btn.getAttribute("data-action");
        const target = btn.getAttribute("data-target");
        if (btn.disabled)
            return;
        const label = target.charAt(0).toUpperCase() + target.slice(1);
        let msg;
        if (action === "upgrade")
            msg = `Upgrade your plan to ${label}?`;
        else
            msg = `Downgrade your plan to ${label}? Some features may become unavailable.`;
        showConfirm(msg, () => changePlan(target));
    });
});
// ── Cancel subscription ──────────────────────────────────────────────────────
const cancelBtn = document.getElementById("cancel_btn");
cancelBtn?.addEventListener("click", () => {
    showConfirm("Cancel your subscription? This will downgrade you to the Free plan.", () => changePlan("free"));
});
// ── API ───────────────────────────────────────────────────────────────────────
async function changePlan(newPlan) {
    try {
        await fetchJSON("/api/admin/company/plan", { method: "PATCH", body: { plan: newPlan }, toastErrors: false });
        currentPlan = newPlan;
        renderBilling();
        showToast(`Plan changed to ${newPlan.charAt(0).toUpperCase() + newPlan.slice(1)}.`, "success");
    }
    catch (e) {
        showToast(e.message, "error");
    }
}
// ── Confirm modal ─────────────────────────────────────────────────────────────
function showConfirm(msg, onYes) {
    const modal = document.getElementById("confirm_modal");
    const text = document.getElementById("confirm_text");
    const yesBtn = document.getElementById("confirm_yes");
    const noBtn = document.getElementById("confirm_no");
    if (!modal || !text || !yesBtn || !noBtn)
        return;
    text.textContent = msg;
    modal.classList.add("active");
    const cleanup = () => modal.classList.remove("active");
    noBtn.onclick = cleanup;
    yesBtn.onclick = () => {
        cleanup();
        onYes();
    };
    modal.onclick = (e) => {
        if (e.target === modal)
            cleanup();
    };
}
