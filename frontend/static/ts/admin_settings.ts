import { showToast, fetchJSON, fetchCompany, formatDateCell } from "./base.js";
import type {
  GraphConfig,
  LocalLLMConfig,
  CompanySettings,
  CompanyOut,
} from "./types.js";
import { PLAN_LIMITS } from "./types.js";

let companyData: CompanyOut | null = null;
let activeGraphIndex: 1 | 2 = 1;
let graphDrafts: { 1: Record<string, unknown>; 2: Record<string, unknown> } = { 1: {}, 2: {} };

loadCompany();

// ── Load & Populate ───────────────────────────────────────────────────────────

async function loadCompany(): Promise<void> {
  const data = await fetchCompany<CompanyOut>();
  if (!data) {
    showToast("Failed to load company settings.", "error");
    return;
  }
  companyData = data;
  populateAll(data);
  loadGraphForm(1);
}

function populateAll(data: CompanyOut): void {
  setInputValue("company_name", data.company_name);

  const planBadge = document.getElementById("plan_badge");
  if (planBadge) {
    planBadge.textContent = data.plan;
    planBadge.className = `plan-badge ${data.plan}`;
  }

  const createdAt = document.getElementById("company_created_at");
  if (createdAt) {
    createdAt.innerHTML = formatDateCell(data.company_created_at);
  }

  const llmCard = document.getElementById("local_llm_card");
  if (llmCard) llmCard.style.display = data.plan === "ultra" ? "" : "none";

  const llm = data.settings?.local_llm_config;
  if (llm) {
    const cb = document.getElementById("llm_enabled") as HTMLInputElement;
    if (cb) cb.checked = llm.enabled;
    setInputValue("llm_base_url", llm.base_url);
    setInputValue("llm_model_name", llm.model_name);
    setInputValue("llm_api_key", llm.api_key ?? "");
    setInputValue("llm_context_window", llm.context_window);
  }

  renderLimits(data);
}

function renderLimits(data: CompanyOut): void {
  const limits = PLAN_LIMITS[data.plan] ?? PLAN_LIMITS["free"];

  const usage = {
    limit_dbs: [data.databases_count, limits.dbs],
    limit_managers: [data.managers_count, limits.managers],
    limit_tables: [data.total_tables_count ?? 0, limits.tables],
    limit_storage: [Number((data.total_storage_mb ?? 0).toFixed(1)), limits.storage_mb],
  };

  const labels: Record<string, string> = {
    limit_dbs: `${usage.limit_dbs[0]}/${usage.limit_dbs[1]}`,
    limit_managers: `${usage.limit_managers[0]}/${usage.limit_managers[1]}`,
    limit_tables: `${usage.limit_tables[0]}/${usage.limit_tables[1]}`,
    limit_storage: `${usage.limit_storage[0]}/${usage.limit_storage[1]} MB`,
  };

  for (const [id, [used, allowed]] of Object.entries(usage) as [string, [number, number]][]) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.textContent = labels[id];
    const over = used > allowed;
    el.classList.toggle("limit-over", over);
    el.title = over ? "Over the limit for your current plan." : "";
  }

  const pillsContainer = document.getElementById("model_pills");
  if (pillsContainer) {
    pillsContainer.innerHTML = "";
    for (const model of limits.allowed_models) {
      const pill = document.createElement("span");
      pill.className = "model-pill";
      pill.textContent = model;
      pillsContainer.appendChild(pill);
    }
  }
}

// ── Graph 1/2 Navigation ──────────────────────────────────────────────────────

const graphPrev = document.getElementById("graph_prev");
const graphNext = document.getElementById("graph_next");

graphPrev?.addEventListener("click", () => {
  saveGraphDraft();
  activeGraphIndex = 1;
  loadGraphForm(1);
});

graphNext?.addEventListener("click", () => {
  saveGraphDraft();
  activeGraphIndex = 2;
  loadGraphForm(2);
});

function loadGraphForm(idx: 1 | 2): void {
  const label = document.getElementById("graph_label");
  if (label) label.textContent = String(idx);

  if (graphPrev) graphPrev.style.opacity = idx === 1 ? "0.3" : "1";
  if (graphNext) graphNext.style.opacity = idx === 2 ? "0.3" : "1";

  const saved = idx === 1
    ? (companyData?.settings?.graph_config_1 as unknown as Record<string, unknown>) ?? {}
    : (companyData?.settings?.graph_config_2 as unknown as Record<string, unknown>) ?? {};

  const draft = graphDrafts[idx];
  const source = { ...saved, ...draft };

  setSelectValue("graph_type", (source.graph_type as string) ?? "bar");
  setInputValue("graph_title", (source.title as string) ?? "");
  setInputValue("graph_x_column", (source.x_column as string) ?? "");
  setSelectValue("graph_x_format", (source.x_format as string) ?? "text");
  setInputValue("graph_y_column", (source.y_column as string) ?? "");
  setSelectValue("graph_y_format", (source.y_format as string) ?? "currency");
  setSelectValue("graph_range_mode", (source.data_range_mode as string) ?? "all");
  setInputValue("graph_range_limit", (source.data_range_limit as number) ?? 12);

  applyGraphFieldVisibility();
}

function saveGraphDraft(): void {
  const idx = activeGraphIndex;
  graphDrafts[idx] = {
    graph_type: getSelectVal("graph_type"),
    title: getVal("graph_title") || null,
    x_column: getVal("graph_x_column") || null,
    x_format: getSelectVal("graph_x_format"),
    y_column: getVal("graph_y_column") || null,
    y_format: getSelectVal("graph_y_format"),
    data_range_mode: getSelectVal("graph_range_mode"),
    data_range_limit: getNum("graph_range_limit"),
  };
}

// ── Graph conditional fields ──────────────────────────────────────────────────

const graphTypeSelect = document.getElementById("graph_type") as HTMLSelectElement;
graphTypeSelect?.addEventListener("change", applyGraphFieldVisibility);

function applyGraphFieldVisibility(): void {
  const type = graphTypeSelect?.value ?? "bar";

  document.querySelectorAll<HTMLElement>("[data-graph-for]").forEach((el) => {
    const rule = (el.getAttribute("data-graph-for") || "all").trim();
    const tokens = rule.split(/\s+/).filter(Boolean);
    el.style.display = graphRuleMatches(tokens, type) ? "" : "none";
  });

  toggleRangeLimit();
}

function graphRuleMatches(tokens: string[], type: string): boolean {
  // Supports space-separated rules like "all", "pie", "!pie",
  // "!pie !scatter": negated tokens hide the field for those chart types,
  // positive tokens show it only for those chart types.
  const negated = tokens.filter((t) => t.startsWith("!")).map((t) => t.slice(1));
  const positive = tokens.filter((t) => !t.startsWith("!") && t !== "all");
  if (negated.includes(type)) return false;
  if (positive.length === 0) return true;
  return positive.includes(type);
}

const rangeMode = document.getElementById("graph_range_mode") as HTMLSelectElement;
rangeMode?.addEventListener("change", toggleRangeLimit);

function toggleRangeLimit(): void {
  const group = document.getElementById("range_limit_group");
  const mode = rangeMode?.value;
  if (group) group.style.display = mode === "limit" ? "flex" : "none";
}

// ── Save handlers ─────────────────────────────────────────────────────────────

document.querySelectorAll<HTMLButtonElement>(".settings-save").forEach((btn) => {
  btn.addEventListener("click", () => {
    const card = btn.getAttribute("data-card");
    if (card === "company") saveCompanyInfo();
    else if (card === "graph") saveGraph();
    else if (card === "local_llm") saveLocalLLM();
  });
});

async function patchSettings(body: Record<string, unknown>): Promise<boolean> {
  try {
    await fetchJSON("/api/admin/company", { method: "PATCH", body, toastErrors: false });
    showToast("Settings saved.", "success");
    return true;
  } catch (e) {
    showToast((e as Error).message, "error");
    return false;
  }
}

async function saveCompanyInfo(): Promise<void> {
  const name = getVal("company_name");
  if (!name) {
    showToast("Company name cannot be empty.", "error");
    return;
  }
  const ok = await patchSettings({ company_name: name });
  if (ok && companyData) companyData.company_name = name;
}

async function saveGraph(): Promise<void> {
  const x = getVal("graph_x_column");
  const y = getVal("graph_y_column");
  if (!x || !y) {
    showToast("X Column and Y Column are required.", "error");
    return;
  }
  saveGraphDraft();
  const key = `graph_config_${activeGraphIndex}`;
  const body = {
    settings: {
      [key]: graphDrafts[activeGraphIndex],
    },
  };
  const ok = await patchSettings(body);
  if (ok && companyData) {
    (companyData.settings as unknown as Record<string, unknown>)[key] = { ...graphDrafts[activeGraphIndex] };
  }
}

async function saveLocalLLM(): Promise<void> {
  const enabled = (document.getElementById("llm_enabled") as HTMLInputElement)?.checked ?? false;
  const baseUrl = getVal("llm_base_url");
  const modelName = getVal("llm_model_name");
  if (enabled) {
    if (!baseUrl) {
      showToast("Base URL is required when the local LLM is enabled.", "error");
      return;
    }
    if (!modelName) {
      showToast("Model name is required when the local LLM is enabled.", "error");
      return;
    }
  }
  const body = {
    settings: {
      local_llm_config: {
        enabled,
        base_url: baseUrl || "http://localhost:11434",
        model_name: modelName || "llama3",
        api_key: getVal("llm_api_key") || null,
        context_window: getNum("llm_context_window") || 8192,
      },
    },
  };
  const ok = await patchSettings(body);
  if (ok && companyData) {
    companyData.settings.local_llm_config = body.settings.local_llm_config as LocalLLMConfig;
  }
}

// ── Test Local LLM ────────────────────────────────────────────────────────────

const testLlmBtn = document.getElementById("test_llm_btn") as HTMLButtonElement | null;
testLlmBtn?.addEventListener("click", async () => {
  testLlmBtn.textContent = "Testing...";
  testLlmBtn.disabled = true;

  try {
    const data = await fetchJSON<{ message?: string; detail?: string; success?: boolean }>(
      "/api/admin/company/test-local-llm",
      { method: "POST", toastErrors: false },
    );

    const msg = data.message || data.detail || "Unknown result.";
    showToast(msg, data.success !== false ? "success" : "error");
  } catch (e) {
    showToast((e as Error).message, "error");
  }

  testLlmBtn.textContent = "Test Connection";
  testLlmBtn.disabled = false;
});

// ── Helpers ───────────────────────────────────────────────────────────────────

function setInputValue(id: string, value: string | number): void {
  const el = document.getElementById(id) as HTMLInputElement;
  if (el) el.value = String(value);
}

function setSelectValue(id: string, value: string): void {
  const el = document.getElementById(id) as HTMLSelectElement;
  if (el) el.value = value;
}

function getVal(id: string): string {
  return (document.getElementById(id) as HTMLInputElement)?.value?.trim() ?? "";
}

function getNum(id: string): number {
  return parseFloat((document.getElementById(id) as HTMLInputElement)?.value) || 0;
}

function getSelectVal(id: string): string {
  return (document.getElementById(id) as HTMLSelectElement)?.value ?? "";
}
