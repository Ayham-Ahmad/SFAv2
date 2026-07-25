import { showToast } from "./base.js";

// ── Interfaces ────────────────────────────────────────────────────────────────

interface GraphConfig {
  graph_type: string;
  title: string | null;
  x_column: string | null;
  x_format: string;
  y_column: string | null;
  y_format: string;
  data_range_mode: string | null;
  data_range_limit: number | null;
}

interface LocalLLMConfig {
  enabled: boolean;
  base_url: string;
  model_name: string;
  api_key: string | null;
  context_window: number;
}

interface CompanySettings {
  graph_config_1: GraphConfig;
  graph_config_2: GraphConfig;
  local_llm_config: LocalLLMConfig;
}

interface CompanyOut {
  company_id: number;
  company_name: string;
  plan: string;
  settings: CompanySettings;
  databases_count: number;
  managers_count: number;
  total_tables_count: number;
  total_storage_mb: number;
  company_created_at: string;
}

const PLAN_LIMITS: Record<string, { dbs: number; managers: number; tables: number; storage_mb: number; allowed_models: string[] }> = {
  free: { dbs: 1, managers: 2, tables: 20, storage_mb: 50, allowed_models: ["llama-3.1-8b-instant"] },
  pro: { dbs: 5, managers: 10, tables: 100, storage_mb: 500, allowed_models: ["llama-3.1-8b-instant", "llama-3.3-70b-versatile"] },
  ultra: { dbs: 20, managers: 50, tables: 1000, storage_mb: 5000, allowed_models: ["llama-3.1-8b-instant", "llama-3.3-70b-versatile", "local-llm"] },
};

let companyData: CompanyOut | null = null;
let activeGraphIndex: 1 | 2 = 1;
let graphDrafts: { 1: Record<string, unknown>; 2: Record<string, unknown> } = { 1: {}, 2: {} };

loadCompany();

// ── Load & Populate ───────────────────────────────────────────────────────────

async function loadCompany(): Promise<void> {
  const response = await fetch("/api/admin/company", { credentials: "include" });
  if (!response.ok) {
    showToast("Failed to load company settings.", "error");
    return;
  }

  companyData = await response.json();
  populateAll(companyData);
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
    createdAt.textContent = new Date(data.company_created_at).toLocaleDateString();
  }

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

  setText("limit_dbs", `${data.databases_count}/${limits.dbs}`);
  setText("limit_managers", `${data.managers_count}/${limits.managers}`);
  setText("limit_tables", `${data.total_tables_count ?? 0}/${limits.tables}`);
  setText("limit_storage", `${(data.total_storage_mb ?? 0).toFixed(1)}/${limits.storage_mb} MB`);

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
    ? (companyData?.settings?.graph_config_1 as Record<string, unknown>) ?? {}
    : (companyData?.settings?.graph_config_2 as Record<string, unknown>) ?? {};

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
  const isPie = type === "pie";

  document.querySelectorAll<HTMLElement>("[data-graph-for]").forEach((el) => {
    const rule = el.getAttribute("data-graph-for")!;
    if (rule === "all") {
      el.style.display = "";
    } else if (rule === "pie") {
      el.style.display = isPie ? "" : "none";
    } else if (rule === "!pie") {
      el.style.display = isPie ? "none" : "";
    }
  });

  toggleRangeLimit();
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
  const response = await fetch("/api/admin/company", {
    method: "PATCH",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  if (response.ok) {
    showToast("Settings saved.", "success");
    return true;
  } else {
    const data = await response.json();
    showToast(data.detail || "Failed to save.", "error");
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
  saveGraphDraft();
  const key = `graph_config_${activeGraphIndex}`;
  const body = {
    settings: {
      [key]: graphDrafts[activeGraphIndex],
    },
  };
  const ok = await patchSettings(body);
  if (ok && companyData) {
    (companyData.settings as Record<string, unknown>)[key] = { ...graphDrafts[activeGraphIndex] };
  }
}

async function saveLocalLLM(): Promise<void> {
  const body = {
    settings: {
      local_llm_config: {
        enabled: (document.getElementById("llm_enabled") as HTMLInputElement)?.checked ?? false,
        base_url: getVal("llm_base_url") || "http://localhost:11434",
        model_name: getVal("llm_model_name") || "llama3",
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

const testLlmBtn = document.getElementById("test_llm_btn");
testLlmBtn?.addEventListener("click", async () => {
  testLlmBtn.textContent = "Testing...";
  testLlmBtn.disabled = true;

  const response = await fetch("/api/admin/company/test-local-llm", {
    method: "POST",
    credentials: "include",
  });

  const data = await response.json();
  showToast(data.message || "Test complete.", data.success ? "success" : "error");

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

function setText(id: string, value: string): void {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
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
