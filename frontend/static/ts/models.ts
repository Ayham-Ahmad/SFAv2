import { showToast, confirmDoubleAction, escapeHtml, fetchJSON, getCsrfToken, showModal, hideModal, bindModalKeydown, formatDateCell } from "./base.js";

interface ModelConfig {
  model_config_id: number;
  model_id: string;
  display_name: string;
  provider: string;
  input_price: number;
  output_price: number;
  input_price_cache_hit: number | null;
  context_window: number;
  plans: string[];
  active: boolean;
  role: string;
  is_intent_model: boolean;
  thinking_enabled: boolean;
  added_at: string;
}

const MODEL_ROLE_TESTING = "testing";

const tableBody = document.querySelector<HTMLTableSectionElement>("#models_table_body");
const countEl = document.getElementById("models_count");
const addBtn = document.getElementById("add_model_btn") as HTMLButtonElement | null;
const modal = document.getElementById("model_modal") as HTMLElement | null;
const modalTitle = document.getElementById("modal_title") as HTMLElement | null;
const form = document.getElementById("model_form") as HTMLFormElement | null;
const cancelBtn = document.getElementById("modal_cancel_btn") as HTMLButtonElement | null;
const intentCheck = document.getElementById("field_is_intent_model") as HTMLInputElement | null;
const roleCheck = document.getElementById("field_role_testing") as HTMLInputElement | null;
const providerSelect = document.getElementById("field_provider") as HTMLSelectElement | null;
const thinkingCheck = document.getElementById("field_thinking_enabled") as HTMLInputElement | null;
const planCheckboxes = () => form?.querySelectorAll<HTMLInputElement>("input[name='plans']") ?? [];

let editingId: number | null = null;
let prevIntent = false;
let modalFocusReturn: HTMLElement | null = null;
let existingModelIds: Set<string> = new Set();

const PLAN_LABELS: Record<string, string> = { free: "F", pro: "P", ultra: "U" };

loadModels();

async function loadModels(): Promise<void> {
  if (!tableBody) return;
  tableBody.innerHTML = "<tr><td colspan='12'>Loading...</td></tr>";

  try {
    const models: ModelConfig[] = await fetchJSON<ModelConfig[]>("/api/super-admin/models", { toastErrors: false });
    if (countEl) {
      const active = models.filter((m) => m.active).length;
      countEl.textContent = `${active} active / ${models.length} total`;
    }
    tableBody.innerHTML = "";
    existingModelIds.clear();

    for (const m of models) {
      existingModelIds.add(m.model_id);
    }

    if (models.length === 0) {
      tableBody.innerHTML = "<tr><td colspan='12'>No models found.</td></tr>";
      return;
    }

    for (const m of models) {
      const tr = document.createElement("tr");
      const date = formatDateCell(m.added_at);
      const status = m.active
        ? '<span class="status-label active">Active</span>'
        : '<span class="status-label inactive">Inactive</span>';
      const plans = Array.isArray(m.plans) && m.plans.length > 0
        ? m.plans.map((p: string) => `<span class="plan-badge ${p}" data-tooltip="${escapeHtml(p)}">${PLAN_LABELS[p] || escapeHtml(p)}</span>`).join(" ")
        : "-";

      const shortId = m.model_id.length > 30 ? m.model_id.slice(0, 30) + "..." : m.model_id;

      const roles: string[] = [];
      if (m.is_intent_model) roles.push('<span class="role-badge role-intent" data-tooltip="Intent Model">I</span>');
      if (m.role === MODEL_ROLE_TESTING) roles.push('<span class="role-badge role-testing" data-tooltip="Testing Model">T</span>');
      if (m.thinking_enabled) roles.push('<span class="role-badge role-thinking" data-tooltip="Thinking mode (DeepSeek)">TH</span>');
      const roleCell = roles.length > 0 ? roles.join("") : "-";
      const provider = m.provider || "groq";

      tr.innerHTML = `
        <td data-tooltip="${escapeHtml(m.model_id)}"><code>${escapeHtml(shortId)}</code></td>
        <td class="role-cell-col">${roleCell}</td>
        <td data-tooltip="${escapeHtml(m.display_name)}">${escapeHtml(m.display_name)}</td>
        <td><span class="plan-badge" data-tooltip="Routes to ${escapeHtml(provider)}">${escapeHtml(provider)}</span></td>
        <td>$${m.input_price.toFixed(6).replace(/\.?0+$/, "")}</td>
        <td>${m.input_price_cache_hit != null ? "$" + m.input_price_cache_hit.toFixed(6).replace(/\.?0+$/, "") : '<span class="text-muted" data-tooltip="Uses the input price">—</span>'}</td>
        <td>$${m.output_price.toFixed(6).replace(/\.?0+$/, "")}</td>
        <td>${formatContextWindow(m.context_window)}</td>
        <td>${plans}</td>
        <td><button class="toggle-btn" data-id="${m.model_config_id}" data-active="${m.active}">${status}</button></td>
        <td>${date}</td>
        <td class="actions-cell">
            <button class="action-btn edit-btn" data-id="${m.model_config_id}" data-tooltip="Edit">&#9998;</button>
            <button class="action-btn delete-btn" data-id="${m.model_config_id}" data-name="${escapeHtml(m.display_name)}" data-tooltip="Delete">&#128465;</button>
        </td>
      `;
      tableBody.appendChild(tr);
    }

    tableBody.querySelectorAll<HTMLButtonElement>(".toggle-btn").forEach((btn) => {
      btn.addEventListener("click", () => toggleModel(Number(btn.dataset.id)));
    });

    tableBody.querySelectorAll<HTMLButtonElement>(".edit-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const model = models.find((m) => m.model_config_id === Number(btn.dataset.id));
        if (model) openEditModal(model, btn as HTMLElement);
      });
    });

    tableBody.querySelectorAll<HTMLButtonElement>(".delete-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = Number(btn.dataset.id);
        const name = btn.dataset.name || "this model";
        confirmDoubleAction(`Delete "${name}"? This cannot be undone.`, () => deleteModel(id));
      });
    });
  } catch (e) {
    tableBody.innerHTML = "<tr><td colspan='12'>Failed to load models.</td></tr>";
    showToast((e as Error).message, "error");
  }
}

function formatContextWindow(n: number): string {
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(1)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

function openModal(returnFocusTo?: HTMLElement): void {
  modalFocusReturn = returnFocusTo || null;
  showModal(modal);
}

function closeModal(): void {
  hideModal(modal, modalFocusReturn);
  modalFocusReturn = null;
  if (form) form.reset();
  editingId = null;
  prevIntent = false;
  if (modalTitle) modalTitle.textContent = "Add Model";
  const modelIdInput = form?.elements.namedItem("model_id") as HTMLInputElement | null;
  if (modelIdInput) modelIdInput.readOnly = false;
  for (const cb of planCheckboxes()) { cb.disabled = false; }
}

bindModalKeydown(modal, closeModal);

function openEditModal(model: ModelConfig, returnFocusTo?: HTMLElement): void {
  openModal(returnFocusTo);
  editingId = model.model_config_id;
  if (modalTitle) modalTitle.textContent = "Edit Model";

  const fields: Record<string, string | number> = {
    model_id: model.model_id,
    display_name: model.display_name,
    provider: model.provider || "groq",
    input_price: model.input_price,
    input_price_cache_hit: model.input_price_cache_hit ?? "",
    output_price: model.output_price,
    context_window: model.context_window,
  };

  for (const [name, value] of Object.entries(fields)) {
    const el = form?.elements.namedItem(name) as HTMLInputElement | HTMLSelectElement | null;
    if (el) el.value = String(value);
  }

  const planCbs = planCheckboxes();
  if (planCbs.length > 0) {
    const allowedPlans: string[] = Array.isArray(model.plans) ? model.plans : [];
    planCbs.forEach((cb) => {
      cb.checked = allowedPlans.includes(cb.value);
    });
  }

  const modelIdInput = form?.elements.namedItem("model_id") as HTMLInputElement | null;
  if (modelIdInput) modelIdInput.readOnly = true;

  prevIntent = model.is_intent_model;
  if (intentCheck) intentCheck.checked = model.is_intent_model;
  if (roleCheck) roleCheck.checked = model.role === MODEL_ROLE_TESTING;
  if (thinkingCheck) thinkingCheck.checked = !!model.thinking_enabled;
}

addBtn?.addEventListener("click", () => {
  editingId = null;
  prevIntent = false;
  if (modalTitle) modalTitle.textContent = "Add Model";
  if (form) form.reset();
  if (intentCheck) intentCheck.checked = false;
  if (roleCheck) roleCheck.checked = false;
  const modelIdInput = form?.elements.namedItem("model_id") as HTMLInputElement | null;
  if (modelIdInput) modelIdInput.readOnly = false;
  for (const cb of planCheckboxes()) { cb.disabled = false; }
  openModal();
});

cancelBtn?.addEventListener("click", closeModal);

modal?.addEventListener("click", (e) => {
  if (e.target === modal) closeModal();
});

form?.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!form) return;

  const modelIdInput = form.elements.namedItem("model_id") as HTMLInputElement;
  const displayNameInput = form.elements.namedItem("display_name") as HTMLInputElement;
  const inputPriceEl = form.elements.namedItem("input_price") as HTMLInputElement;
  const cachePriceEl = form.elements.namedItem("input_price_cache_hit") as HTMLInputElement;
  const outputPriceEl = form.elements.namedItem("output_price") as HTMLInputElement;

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

  const planCbs = form.querySelectorAll<HTMLInputElement>("input[name='plans']:checked");
  const selectedPlans: string[] = [];
  planCbs.forEach((cb) => selectedPlans.push(cb.value));

  const data: Record<string, string | number | boolean | string[] | null> = {
    model_id: modelId,
    display_name: displayName,
    provider: providerSelect?.value || "groq",
    input_price: parseFloat(inputPrice) || 0,
    input_price_cache_hit: cachePriceEl.value.trim() === "" ? null : parseFloat(cachePriceEl.value) || 0,
    output_price: parseFloat(outputPrice) || 0,
    context_window: parseInt((form.elements.namedItem("context_window") as HTMLInputElement).value) || 0,
    plans: selectedPlans,
    active: false,
    role: roleCheck?.checked ? MODEL_ROLE_TESTING : "",
    thinking_enabled: thinkingCheck?.checked ?? false,
  };

  const wantIntent = intentCheck?.checked ?? false;

  const needIntentConfirm = wantIntent && !prevIntent;

  const doSave = async (): Promise<void> => {
    try {
      let savedId = editingId;
      if (editingId) {
        const { model_id: _, ...updateData } = data;
        await fetchJSON(`/api/super-admin/models/${editingId}`, { method: "PATCH", body: updateData, toastErrors: false });
      } else {
        const created: ModelConfig = await fetchJSON<ModelConfig>("/api/super-admin/models", { method: "POST", body: data, toastErrors: false });
        savedId = created.model_config_id;
      }

      if (savedId) {
        if (wantIntent !== prevIntent) {
          await fetch(`/api/super-admin/models/${savedId}/set-intent`, { method: "PATCH", credentials: "include", headers: { "X-CSRF-Token": getCsrfToken() } });
        }
      }

      const isEdit = !!editingId;
      closeModal();
      loadModels();
      showToast(isEdit ? "Model updated." : "Model created.", "success");
    } catch (e) {
      showToast((e as Error).message, "error");
    }
  };

  if (needIntentConfirm) {
    confirmDoubleAction(
      "Set this model as the Intent model? This model will classify user queries into intent categories (GREETING, FINANCIAL, ANALYSIS, IRRELEVANT) " +
      "and must return structured JSON with {intent, complexity, confidence, response}. " +
      "Only one Intent model can be active at a time — the previous one will be unset.",
      doSave
    );
  } else {
    doSave();
  }
});

async function toggleModel(configId: number): Promise<void> {
  try {
    await fetchJSON(`/api/super-admin/models/${configId}/toggle`, { method: "PATCH", toastErrors: false });
    loadModels();
    showToast("Model status toggled.", "success");
  } catch (e) {
    showToast((e as Error).message, "error");
  }
}

async function deleteModel(configId: number): Promise<void> {
  try {
    await fetchJSON(`/api/super-admin/models/${configId}`, { method: "DELETE", toastErrors: false });
    loadModels();
    showToast("Model deleted.", "success");
  } catch (e) {
    showToast((e as Error).message, "error");
  }
}
