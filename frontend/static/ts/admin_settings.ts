import { showToast, fetchJSON, fetchCompany, getPlanLimits, formatDateCell, escapeHtml } from "./base.js";
import { GRAPH_TYPES, METRIC_FORMATS } from "./chart_enums.js";
import { initMultiSelect, refreshMultiSelect, syncMultiSelect } from "./multiselect.js";
import type {
  GraphConfig,
  LocalLLMConfig,
  CompanySettings,
  CompanyOut,
  SchemaTent,
} from "./types.js";

let companyData: CompanyOut | null = null;
let activeGraphIndex: 1 | 2 = 1;
let schemaTree: SchemaTent[] = [];
let graphDrafts: { 1: Record<string, unknown>; 2: Record<string, unknown> } = { 1: {}, 2: {} };

populateEnumSelects();
initMultiSelect("graph_ohlc_columns");
initMultiSelect("graph_value_columns");
loadCompany();

function populateEnumSelects(): void {
  const typeSel = document.getElementById("graph_type") as HTMLSelectElement | null;
  if (typeSel) {
    typeSel.innerHTML = GRAPH_TYPES.map(
      (t) => `<option value="${t}">${t.charAt(0).toUpperCase() + t.slice(1)}</option>`,
    ).join("");
  }
  for (const id of ["graph_x_format", "graph_y_format", "graph_y2_format", "graph_x2_format"]) {
    const sel = document.getElementById(id) as HTMLSelectElement | null;
    if (sel) {
      sel.innerHTML = METRIC_FORMATS.map(
        (f) => `<option value="${f}">${f.charAt(0).toUpperCase() + f.slice(1)}</option>`,
      ).join("");
    }
  }
}

// ── Load & Populate ───────────────────────────────────────────────────────────

async function loadCompany(): Promise<void> {
  const data = await fetchCompany<CompanyOut>();
  if (!data) {
    showToast("Failed to load company settings.", "error");
    return;
  }
  companyData = data;
  populateAll(data);
  await loadSchemaTree();
  loadGraphForm(1);
}

async function loadSchemaTree(): Promise<void> {
  try {
    const data = await fetchJSON<{ tents: SchemaTent[] }>("/api/chat/schema-tree", { toastErrors: false });
    schemaTree = data?.tents || [];
  } catch {
    schemaTree = [];
  }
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

  const liveDefault = (data.settings as unknown as Record<string, unknown>)?.live_poll_seconds as number | undefined;
  setInputValue("graph_live_poll_seconds", liveDefault ?? 15);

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
  const limits = getPlanLimits(data);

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
  if (label) label.textContent = `Pinned Graph ${idx}`;

  if (graphPrev) graphPrev.style.opacity = idx === 1 ? "0.3" : "1";
  if (graphNext) graphNext.style.opacity = idx === 2 ? "0.3" : "1";

  const saved = idx === 1
    ? (companyData?.settings?.graph_config_1 as unknown as Record<string, unknown>) ?? {}
    : (companyData?.settings?.graph_config_2 as unknown as Record<string, unknown>) ?? {};

  const draft = graphDrafts[idx];
  const source = { ...saved, ...draft };

  setSelectValue("graph_type", (source.graph_type as string) ?? "bar");
  setInputValue("graph_title", (source.title as string) ?? "");
  setSelectValue("graph_x_format", (source.x_format as string) ?? "text");
  setSelectValue("graph_y_format", (source.y_format as string) ?? "currency");
  setSelectValue("graph_y2_format", (source.y2_format as string) ?? "percent");
  setSelectValue("graph_x2_format", (source.x2_format as string) ?? "text");
  setSelectValue("graph_range_mode", (source.data_range_mode as string) ?? "all");
  setInputValue("graph_range_limit", (source.data_range_limit as number) ?? 12);
  setInputValue("graph_x2_every_n", (source.x2_every_n as number) ?? "");
  setInputValue("graph_x_every_n", (source.x_every_n as number) ?? "");
  setInputValue("graph_bins", (source.bins as number) ?? "");
  setCheckValue("graph_horizontal", !!source.horizontal);
  setCheckValue("graph_stacked", !!source.stacked);
  setInputValue("graph_live_interval", (source.live_poll_seconds as number) ?? "");

  populateGraphPickers(source);
  applyGraphFieldVisibility();
}

function populateGraphPickers(source: Record<string, unknown>): void {
  const tentSel = document.getElementById("graph_tent") as HTMLSelectElement;
  const tableSel = document.getElementById("graph_table") as HTMLSelectElement;
  if (!tentSel || !tableSel) return;

  const currentTent = Number(source.tent_id) || 0;

  tentSel.innerHTML = '<option value="">Select database...</option>' +
    schemaTree.map((t) => `<option value="${t.tent_id}">${escapeHtml(t.tent_name)}</option>`).join("");
  tentSel.value = String(currentTent);
  // Force the "Select database..." placeholder when nothing is configured.
  if (!tentSel.value) tentSel.selectedIndex = 0;

  const selectedTable = (source.table as string) || "";
  tableSel.innerHTML = '<option value="">Select table...</option>' +
    (tentFor(currentTent)?.tables || []).map((t) => `<option value="${escapeHtml(t.name)}">${escapeHtml(t.name)}</option>`).join("");
  tableSel.value = selectedTable;
  if (!tableSel.value) tableSel.selectedIndex = 0;

  populateColumnOptions(currentTent, selectedTable, source);

  setSelectValue("graph_x_column", (source.x_column as string) ?? "");
  setSelectValue("graph_y_column", (source.y_column as string) ?? "");
  setSelectValue("graph_x2_column", (source.x2_column as string) ?? "");
}

function tentFor(tentId: number): SchemaTent | undefined {
  return schemaTree.find((t) => t.tent_id === tentId);
}

function populateColumnOptions(tentId: number, tableName: string, source?: Record<string, unknown>): void {
  const table = tentFor(tentId)?.tables.find((t) => t.name === tableName);
  const cols = table?.columns || [];

  fillColumnSelect("graph_x_column", cols);
  fillColumnSelect("graph_y_column", cols);
  fillColumnSelect("graph_x2_column", cols, true);
  fillColumnSelect("graph_y2_columns", cols, true);
  fillColumnSelect("graph_label_column", cols, true);
  fillColumnSelect("graph_size_column", cols, true);
  fillMultiColumnSelect("graph_ohlc_columns", cols);
  fillMultiColumnSelect("graph_value_columns", cols);

  setSelectValue("graph_y2_columns", ((source?.y2_columns as string[]) || [])[0] ?? "");
  setSelectValue("graph_label_column", (source?.label_column as string) ?? "");
  setSelectValue("graph_size_column", (source?.size_column as string) ?? "");
  setMultiSelectValue("graph_ohlc_columns", (source?.ohlc_columns as string[]) || []);
  setMultiSelectValue("graph_value_columns", (source?.value_columns as string[]) || []);
}

function fillColumnSelect(id: string, cols: string[], allowNone = false): void {
  const sel = document.getElementById(id) as HTMLSelectElement;
  if (!sel) return;
  const options = allowNone ? '<option value="">None</option>' : '<option value="">Select column...</option>';
  sel.innerHTML = options + cols.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("");
}

function fillMultiColumnSelect(id: string, cols: string[]): void {
  const sel = document.getElementById(id) as HTMLSelectElement;
  if (!sel) return;
  sel.multiple = true;
  sel.innerHTML = cols.map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("");
  refreshMultiSelect(id);
}

const graphTentSel = document.getElementById("graph_tent") as HTMLSelectElement | null;
const graphTableSel = document.getElementById("graph_table") as HTMLSelectElement | null;

graphTentSel?.addEventListener("change", () => {
  const tentId = Number(graphTentSel.value) || 0;
  if (graphTableSel) {
    graphTableSel.innerHTML = '<option value="">Select table...</option>' +
      (tentFor(tentId)?.tables || []).map((t) => `<option value="${escapeHtml(t.name)}">${escapeHtml(t.name)}</option>`).join("");
    graphTableSel.value = "";
  }
  populateColumnOptions(tentId, "");
});

graphTableSel?.addEventListener("change", () => {
  const tentId = Number(graphTentSel?.value) || 0;
  populateColumnOptions(tentId, graphTableSel.value || "");
});

function saveGraphDraft(): void {
  const idx = activeGraphIndex;
  graphDrafts[idx] = {
    graph_type: getSelectVal("graph_type"),
    title: getVal("graph_title") || null,
    tent_id: getNum("graph_tent") || null,
    table: getVal("graph_table") || null,
    x_column: getSelectVal("graph_x_column") || null,
    x_format: getSelectVal("graph_x_format"),
    x_every_n: getNum("graph_x_every_n") || null,
    y_column: getSelectVal("graph_y_column") || null,
    y_format: getSelectVal("graph_y_format"),
    y2_columns: (() => { const v = getSelectVal("graph_y2_columns"); return v ? [v] : []; })(),
    y2_format: getSelectVal("graph_y2_format"),
    x2_column: getSelectVal("graph_x2_column") || null,
    x2_format: getSelectVal("graph_x2_format"),
    x2_every_n: getNum("graph_x2_every_n") || null,
    horizontal: getCheckVal("graph_horizontal"),
    stacked: getCheckVal("graph_stacked"),
    label_column: getSelectVal("graph_label_column") || null,
    size_column: getSelectVal("graph_size_column") || null,
    bins: getNum("graph_bins") || null,
    ohlc_columns: getMultiSelectVals("graph_ohlc_columns"),
    value_columns: getMultiSelectVals("graph_value_columns"),
    data_range_mode: getSelectVal("graph_range_mode"),
    data_range_limit: getNum("graph_range_limit"),
    live_poll_seconds: getNum("graph_live_interval") || null,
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
  const tentId = getNum("graph_tent");
  const table = getVal("graph_table");
  if (!tentId || !table) {
    showToast("Database and Table are required.", "error");
    return;
  }

  const type = getSelectVal("graph_type");
  const x = getSelectVal("graph_x_column");
  const y = getSelectVal("graph_y_column");
  const label = getSelectVal("graph_label_column");
  const size = getSelectVal("graph_size_column");
  const ohlc = getMultiSelectVals("graph_ohlc_columns");
  const values = getMultiSelectVals("graph_value_columns");

  let missing: string | null = null;
  if (type === "candlestick") {
    if (!x) missing = "X Column";
    else if (ohlc.length < 4) missing = "OHLC Columns (open, high, low, close)";
  } else if (type === "bubble") {
    if (!x) missing = "X Column";
    else if (!y) missing = "Y Column";
    else if (!size) missing = "Size Column";
  } else if (type === "histogram") {
    if (!y) missing = "Y Column (value)";
  } else if (type === "box") {
    if (!label) missing = "Label Column";
    else if (!y) missing = "Y Column (value)";
  } else if (type === "heatmap") {
    if (!x) missing = "X Column";
    else if (values.length === 0) missing = "Value Columns";
  } else if (type === "waterfall") {
    if (!x) missing = "X Column";
    else if (!y) missing = "Y Column (value)";
  } else {
    if (!x) missing = "X Column";
    else if (!y) missing = "Y Column";
  }
  if (missing) {
    showToast(`${missing} is required for ${type}.`, "error");
    return;
  }

  saveGraphDraft();
  const key = `graph_config_${activeGraphIndex}`;
  const liveDefault = getNum("graph_live_poll_seconds") || null;
  const body = {
    settings: {
      live_poll_seconds: liveDefault,
      [key]: graphDrafts[activeGraphIndex],
    },
  };
  const ok = await patchSettings(body);
  if (ok && companyData) {
    const settings = companyData.settings as unknown as Record<string, unknown>;
    settings[key] = { ...graphDrafts[activeGraphIndex] };
    settings.live_poll_seconds = liveDefault;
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

function getMultiSelectVals(id: string): string[] {
  const sel = document.getElementById(id) as HTMLSelectElement;
  if (!sel) return [];
  return Array.from(sel.selectedOptions).map((o) => o.value).filter(Boolean);
}

function setMultiSelectValue(id: string, values: string[]): void {
  const sel = document.getElementById(id) as HTMLSelectElement;
  if (!sel) return;
  const wanted = new Set(values);
  for (const opt of Array.from(sel.options)) opt.selected = wanted.has(opt.value);
  syncMultiSelect(id);
}

function getCheckVal(id: string): boolean {
  return (document.getElementById(id) as HTMLInputElement)?.checked ?? false;
}

function setCheckValue(id: string, value: boolean): void {
  const el = document.getElementById(id) as HTMLInputElement;
  if (el) el.checked = value;
}
