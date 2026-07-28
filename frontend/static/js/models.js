import { showToast, confirmDoubleAction } from "./base.js";
const tableBody = document.querySelector("#models_table_body");
const addBtn = document.getElementById("add_model_btn");
const modal = document.getElementById("model_modal");
const modalTitle = document.getElementById("modal_title");
const form = document.getElementById("model_form");
const cancelBtn = document.getElementById("modal_cancel_btn");
const guardCheck = document.getElementById("field_is_guard_model");
const intentCheck = document.getElementById("field_is_intent_model");
const thresholdGroup = document.getElementById("threshold_group");
const planCheckboxes = () => form?.querySelectorAll("input[name='plans']") ?? [];
let editingId = null;
let prevGuard = false;
let prevIntent = false;
let existingModelIds = new Set();
const PLAN_LABELS = { free: "F", pro: "P", ultra: "U" };
loadModels();
guardCheck?.addEventListener("change", () => {
    if (!guardCheck || !intentCheck)
        return;
    if (guardCheck.checked && intentCheck.checked) {
        intentCheck.checked = false;
        showToast("A model cannot be both Guard and Intent.", "error");
    }
    const isGuard = guardCheck.checked;
    if (thresholdGroup)
        thresholdGroup.style.display = isGuard ? "" : "none";
    for (const cb of planCheckboxes()) {
        cb.disabled = isGuard;
        if (isGuard)
            cb.checked = false;
    }
});
intentCheck?.addEventListener("change", () => {
    if (!guardCheck || !intentCheck)
        return;
    if (intentCheck.checked && guardCheck.checked) {
        guardCheck.checked = false;
        if (thresholdGroup)
            thresholdGroup.style.display = "none";
        for (const cb of planCheckboxes()) {
            cb.disabled = false;
        }
        showToast("A model cannot be both Guard and Intent.", "error");
        return;
    }
});
async function loadModels() {
    if (!tableBody)
        return;
    tableBody.innerHTML = "<tr><td colspan='10'>Loading...</td></tr>";
    try {
        const res = await fetch("/api/super-admin/models", { credentials: "include" });
        if (!res.ok)
            throw new Error("Failed to load");
        const models = await res.json();
        tableBody.innerHTML = "";
        existingModelIds.clear();
        for (const m of models) {
            existingModelIds.add(m.model_id);
        }
        if (models.length === 0) {
            tableBody.innerHTML = "<tr><td colspan='10'>No models found.</td></tr>";
            return;
        }
        for (const m of models) {
            const tr = document.createElement("tr");
            const date = new Date(m.added_at).toLocaleDateString();
            const status = m.active
                ? '<span class="status-label active">Active</span>'
                : '<span class="status-label inactive">Inactive</span>';
            const plans = Array.isArray(m.plans) && m.plans.length > 0
                ? m.plans.map((p) => `<span class="plan-badge plan-${p}" title="${escapeHtml(p)}">${PLAN_LABELS[p] || escapeHtml(p)}</span>`).join(" ")
                : "-";
            const shortId = m.model_id.length > 30 ? m.model_id.slice(0, 30) + "..." : m.model_id;
            const roles = [];
            if (m.is_guard_model)
                roles.push('<span class="role-badge role-guard" title="Guard Model">G</span>');
            if (m.is_intent_model)
                roles.push('<span class="role-badge role-intent" title="Intent Model">I</span>');
            const roleCell = roles.length > 0 ? roles.join("") : "-";
            tr.innerHTML = `
        <td title="${escapeHtml(m.model_id)}"><code>${escapeHtml(shortId)}</code></td>
        <td class="role-cell-col">${roleCell}</td>
        <td title="${escapeHtml(m.display_name)}">${escapeHtml(m.display_name)}</td>
        <td>$${m.input_price.toFixed(2)}</td>
        <td>$${m.output_price.toFixed(2)}</td>
        <td>${formatContextWindow(m.context_window)}</td>
        <td>${plans}</td>
        <td><button class="toggle-btn" data-id="${m.model_config_id}" data-active="${m.active}">${status}</button></td>
        <td>${date}</td>
        <td class="actions-cell">
            <button class="action-btn edit-btn" data-id="${m.model_config_id}" title="Edit">&#9998;</button>
            <button class="action-btn delete-btn" data-id="${m.model_config_id}" data-name="${escapeHtml(m.display_name)}" title="Delete">&#128465;</button>
        </td>
      `;
            tableBody.appendChild(tr);
        }
        tableBody.querySelectorAll(".toggle-btn").forEach((btn) => {
            btn.addEventListener("click", () => toggleModel(Number(btn.dataset.id)));
        });
        tableBody.querySelectorAll(".edit-btn").forEach((btn) => {
            btn.addEventListener("click", () => {
                const model = models.find((m) => m.model_config_id === Number(btn.dataset.id));
                if (model)
                    openEditModal(model);
            });
        });
        tableBody.querySelectorAll(".delete-btn").forEach((btn) => {
            btn.addEventListener("click", () => {
                const id = Number(btn.dataset.id);
                const name = btn.dataset.name || "this model";
                confirmDoubleAction(`Delete "${name}"? This cannot be undone.`, () => deleteModel(id));
            });
        });
    }
    catch {
        tableBody.innerHTML = "<tr><td colspan='10'>Failed to load models.</td></tr>";
        showToast("Failed to load models.", "error");
    }
}
function escapeHtml(s) {
    const d = document.createElement("div");
    d.textContent = s;
    return d.innerHTML;
}
function formatContextWindow(n) {
    if (n >= 1_000_000_000)
        return `${(n / 1_000_000_000).toFixed(1)}B`;
    if (n >= 1_000_000)
        return `${(n / 1_000_000).toFixed(1)}M`;
    if (n >= 1_000)
        return `${(n / 1_000).toFixed(1)}K`;
    return String(n);
}
function openModal() {
    if (modal)
        modal.style.display = "flex";
}
function closeModal() {
    if (modal)
        modal.style.display = "none";
    if (form)
        form.reset();
    editingId = null;
    prevGuard = false;
    prevIntent = false;
    if (modalTitle)
        modalTitle.textContent = "Add Model";
    if (thresholdGroup)
        thresholdGroup.style.display = "none";
    const modelIdInput = form?.elements.namedItem("model_id");
    if (modelIdInput)
        modelIdInput.readOnly = false;
    for (const cb of planCheckboxes()) {
        cb.disabled = false;
    }
}
function openEditModal(model) {
    editingId = model.model_config_id;
    if (modalTitle)
        modalTitle.textContent = "Edit Model";
    const fields = {
        model_id: model.model_id,
        display_name: model.display_name,
        input_price: model.input_price,
        output_price: model.output_price,
        context_window: model.context_window,
    };
    for (const [name, value] of Object.entries(fields)) {
        const el = form?.elements.namedItem(name);
        if (el)
            el.value = String(value);
    }
    const planCbs = planCheckboxes();
    if (planCbs.length > 0) {
        const allowedPlans = Array.isArray(model.plans) ? model.plans : [];
        planCbs.forEach((cb) => {
            cb.checked = allowedPlans.includes(cb.value);
        });
    }
    const modelIdInput = form?.elements.namedItem("model_id");
    if (modelIdInput)
        modelIdInput.readOnly = true;
    prevGuard = model.is_guard_model;
    prevIntent = model.is_intent_model;
    if (guardCheck)
        guardCheck.checked = model.is_guard_model;
    if (intentCheck)
        intentCheck.checked = model.is_intent_model;
    if (thresholdGroup)
        thresholdGroup.style.display = model.is_guard_model ? "" : "none";
    for (const cb of planCbs) {
        cb.disabled = model.is_guard_model;
        if (model.is_guard_model)
            cb.checked = false;
    }
    const thresholdInput = form?.elements.namedItem("guard_score_threshold");
    if (thresholdInput)
        thresholdInput.value = String(model.guard_score_threshold);
    openModal();
}
addBtn?.addEventListener("click", () => {
    editingId = null;
    prevGuard = false;
    prevIntent = false;
    existingModelIds.clear();
    if (modalTitle)
        modalTitle.textContent = "Add Model";
    if (form)
        form.reset();
    if (guardCheck)
        guardCheck.checked = false;
    if (intentCheck)
        intentCheck.checked = false;
    if (thresholdGroup)
        thresholdGroup.style.display = "none";
    const modelIdInput = form?.elements.namedItem("model_id");
    if (modelIdInput)
        modelIdInput.readOnly = false;
    for (const cb of planCheckboxes()) {
        cb.disabled = false;
    }
    openModal();
});
cancelBtn?.addEventListener("click", closeModal);
modal?.addEventListener("click", (e) => {
    if (e.target === modal)
        closeModal();
});
form?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!form)
        return;
    const modelIdInput = form.elements.namedItem("model_id");
    const displayNameInput = form.elements.namedItem("display_name");
    const inputPriceEl = form.elements.namedItem("input_price");
    const outputPriceEl = form.elements.namedItem("output_price");
    const modelId = modelIdInput.value.trim();
    const displayName = displayNameInput.value.trim();
    const inputPrice = inputPriceEl.value.trim();
    const outputPrice = outputPriceEl.value.trim();
    if (!modelId) {
        showToast("Model ID is required.", "error");
        return;
    }
    if (!displayName) {
        showToast("Display name is required.", "error");
        return;
    }
    if (inputPrice === "") {
        showToast("Input price is required.", "error");
        return;
    }
    if (outputPrice === "") {
        showToast("Output price is required.", "error");
        return;
    }
    if (!editingId && existingModelIds.has(modelId)) {
        showToast("A model with this ID already exists.", "error");
        return;
    }
    const planCbs = form.querySelectorAll("input[name='plans']:checked");
    const selectedPlans = [];
    planCbs.forEach((cb) => selectedPlans.push(cb.value));
    const data = {
        model_id: modelId,
        display_name: displayName,
        provider: "groq",
        input_price: parseFloat(inputPrice) || 0,
        output_price: parseFloat(outputPrice) || 0,
        context_window: parseInt(form.elements.namedItem("context_window").value) || 0,
        plans: selectedPlans,
        active: false,
        guard_score_threshold: parseFloat(form.elements.namedItem("guard_score_threshold").value) || 0.5,
    };
    const wantGuard = guardCheck?.checked ?? false;
    const wantIntent = intentCheck?.checked ?? false;
    const needGuardConfirm = wantGuard && !prevGuard;
    const needIntentConfirm = wantIntent && !prevIntent;
    const doSave = async () => {
        try {
            let res;
            let savedId = editingId;
            if (editingId) {
                const { model_id: _, ...updateData } = data;
                res = await fetch(`/api/super-admin/models/${editingId}`, {
                    method: "PATCH",
                    credentials: "include",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(updateData),
                });
            }
            else {
                res = await fetch("/api/super-admin/models", {
                    method: "POST",
                    credentials: "include",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(data),
                });
                if (res.ok) {
                    const created = await res.json();
                    savedId = created.model_config_id;
                }
            }
            if (res.ok) {
                if (savedId) {
                    if (wantGuard !== prevGuard) {
                        await fetch(`/api/super-admin/models/${savedId}/set-guard`, { method: "PATCH", credentials: "include" });
                    }
                    if (wantIntent !== prevIntent) {
                        await fetch(`/api/super-admin/models/${savedId}/set-intent`, { method: "PATCH", credentials: "include" });
                    }
                }
                closeModal();
                loadModels();
                showToast(editingId ? "Model updated." : "Model created.", "success");
            }
            else {
                const err = await res.json();
                showToast(err.detail || "Failed to save model.", "error");
            }
        }
        catch {
            showToast("Network error.", "error");
        }
    };
    if (needGuardConfirm) {
        confirmDoubleAction("Set this model as the Guard model? This model will be used to check every user query for prompt injection attacks before processing. " +
            "The model MUST be able to output a single numeric float score (e.g. 0.23) — the Guard agent parses the raw response with float(). " +
            "Only one Guard model can be active at a time — the previous one will be unset.", doSave);
    }
    else if (needIntentConfirm) {
        confirmDoubleAction("Set this model as the Intent model? This model will classify user queries into intent categories (GREETING, FINANCIAL, ANALYSIS, IRRELEVANT) " +
            "and must return structured JSON with {intent, complexity, confidence, response}. " +
            "Only one Intent model can be active at a time — the previous one will be unset.", doSave);
    }
    else {
        doSave();
    }
});
async function toggleModel(configId) {
    try {
        const res = await fetch(`/api/super-admin/models/${configId}/toggle`, {
            method: "PATCH",
            credentials: "include",
        });
        if (res.ok) {
            loadModels();
            showToast("Model status toggled.", "success");
        }
        else {
            showToast("Failed to toggle model.", "error");
        }
    }
    catch {
        showToast("Network error.", "error");
    }
}
async function deleteModel(configId) {
    try {
        const res = await fetch(`/api/super-admin/models/${configId}`, {
            method: "DELETE",
            credentials: "include",
        });
        if (res.ok) {
            loadModels();
            showToast("Model deleted.", "success");
        }
        else {
            showToast("Failed to delete model.", "error");
        }
    }
    catch {
        showToast("Network error.", "error");
    }
}
