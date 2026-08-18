export interface UserOut {
  user_id: number;
  username: string;
  email: string;
  role: string;
  company_id: number | null;
  is_active: boolean;
  user_created_at: string;
  last_login: string | null;
  avatar: string | null;
}

export interface GraphConfig {
  graph_type: string;
  title: string | null;
  tent_id: number | null;
  table: string | null;
  x_column: string | null;
  x_format: string;
  x_every_n: number | null;
  y_column: string | null;
  y_format: string;
  y2_columns: string[] | null;
  y2_format: string;
  x2_column: string | null;
  x2_format: string;
  x2_every_n: number | null;
  horizontal: boolean | null;
  stacked: boolean | null;
  label_column: string | null;
  size_column: string | null;
  bins: number | null;
  ohlc_columns: string[] | null;
  value_columns: string[] | null;
  data_range_mode: string | null;
  data_range_limit: number | null;
}

export interface LocalLLMConfig {
  enabled: boolean;
  base_url: string;
  model_name: string;
  api_key: string | null;
  context_window: number;
}

export interface CompanySettings {
  graph_config_1: GraphConfig;
  graph_config_2: GraphConfig;
  local_llm_config: LocalLLMConfig;
}

export interface PlanLimits {
  dbs: number;
  managers: number;
  tables: number;
  storage_mb: number;
}

export interface CompanyOut {
  company_id: number;
  company_name: string;
  plan: string;
  plan_limits?: PlanLimits;
  settings: CompanySettings;
  databases_count: number;
  managers_count: number;
  total_tables_count: number;
  total_storage_mb: number;
  company_created_at: string;
}

export interface TentOut {
  db_id: number;
  db_name: string;
  db_type: string;
  is_active: boolean;
  is_connected: boolean;
  last_synced: string | null;
  last_ping: string | null;
  db_created_at: string;
  db_status: string;
}

export interface ModelUsage {
  cost: number;
  tokens: number;
  calls: number;
  feedback: number;
  avg_response_time: number;
  avg_memory_usage: number;
  provider?: string;
}

export interface DashboardStatus {
  active_users: number;
  companies: number;
  total_cost: number;
  active_databases: number;
  total_interactions: number;
}

// ── Chat stream / analytics payloads ─────────────────────────────────────────

export interface ChartInstance {
  destroy(): void;
}

export interface TrackingTag {
  name: string;
  label: string;
}

export interface CandlestickPoint {
  x: number;
  o: number;
  h: number;
  l: number;
  c: number;
}

export interface BubblePoint {
  x: number;
  y: number;
  r: number;
}

export interface BoxPoint {
  min: number;
  q1: number;
  median: number;
  q3: number;
  max: number;
  mean: number;
  outliers?: number[];
}

export interface MatrixPoint {
  x: number;
  y: number;
  v: number;
  col: string;
}

export type ChartDatasetValue =
  | number
  | { x: number; y: number }
  | CandlestickPoint
  | BubblePoint
  | BoxPoint
  | MatrixPoint
  | [number, number];

export interface FormatSpec {
  type: string;
  signed?: boolean;
  currency?: string;
  unit?: string;
}

export interface ChartDataset {
  label?: string;
  values: ChartDatasetValue[];
  axis?: string;
  type?: string;
}

export interface ChartAxisLabels {
  x?: string;
  y?: string;
  y2?: string;
  x2?: string;
  x2_labels?: string[];
  x2_values?: string[];
  y_labels?: string[];
}

export interface ChartOptions {
  smooth?: boolean;
  fill_area?: boolean;
  show_points?: boolean;
  horizontal?: boolean;
  show_donut?: boolean;
  stacked?: boolean;
  x_every_n?: number;
  formats?: { x?: FormatSpec | string; y?: FormatSpec | string; y2?: FormatSpec | string; x2?: FormatSpec | string };
}

export interface ChartProvenanceSource {
  label?: string;
  tables?: string[];
  columns?: string[];
}

export interface ChartProvenance {
  tables?: string[];
  columns?: string[];
  sources?: ChartProvenanceSource[];
}

export interface ChartConfig {
  graph_id?: number | string;
  chart_type: string;
  title?: string;
  description?: string;
  labels?: string[];
  datasets?: ChartDataset[];
  axis_labels?: ChartAxisLabels;
  options?: ChartOptions;
  provenance?: ChartProvenance;
  /** True when the graph was built from a re-runnable query and can refresh live. */
  can_live?: boolean;
  /** Per-graph live refresh override (seconds), or null to use the company default. */
  live_poll_seconds?: number | null;
  /** Company-wide live refresh default (seconds). */
  live_poll_default?: number;
  /** Chat-block message shown on the graph once the grace period expires, or null when within limits / during grace. */
  plan_notice?: string | null;
  /** Materialization state: "ok" renders the chart, "error"/"not configured" render a message block instead. */
  state?: "ok" | "not configured" | "error";
  /** Human-readable message shown when state is not "ok". */
  message?: string;
}

export interface PinnedGraph extends ChartConfig {
  state: "ok" | "not configured" | "error";
  message?: string;
}

export interface StepCounts {
  retrieval?: number;
  advisory?: number;
  math?: number;
  graph?: number;
}

export interface AnswerMeta {
  interaction_id?: number;
  agent_steps?: StepCounts;
  citations?: string[];
}

export interface MetaFooter {
  response_time?: number;
  api_call_count?: number;
  memory_usage_mb?: number;
  model_used?: Record<string, { p_tokens?: number; c_tokens?: number }>;
}

export interface HistoryEntry {
  interaction_id?: number;
  created_at: string;
  answer?: string;
  event_log?: ChatStreamEvent[];
  degraded?: boolean;
  agent_steps?: StepCounts;
  model_used?: Record<string, { p_tokens?: number; c_tokens?: number }>;
  response_time?: number;
  api_call_count?: number;
  user_feedback?: boolean;
}

export interface ChatStreamEvent {
  type: string;
  message?: string;
  code?: string;
  name?: string;
  description?: string;
  query_echo?: string;
  tent_ids?: number[];
  tables?: { tables?: string[] }[];
  steps?: string;
  tool?: string;
  friendly?: string;
  detail?: unknown;
  row_count?: number | null;
  columns?: string[];
  verified?: boolean;
  title?: string;
  tag?: TrackingTag;
  label?: string;
  chart_config?: ChartConfig;
  graphs?: ChartConfig[];
  meta?: AnswerMeta;
  citations?: string[];
  degraded?: boolean;
  response_time?: number;
  api_call_count?: number;
  memory_usage_mb?: number;
  model_used?: Record<string, { p_tokens?: number; c_tokens?: number }>;
  chart_type?: string;
  labels?: string[];
  datasets?: ChartDataset[];
  axis_labels?: ChartAxisLabels;
  options?: ChartOptions;
  provenance?: ChartProvenance;
  specialist?: string;
  [key: string]: unknown;
}

export interface SchemaSelection {
  tent_ids: number[] | null;
  tables: Record<number, string[]> | null;
  columns: Record<number, Record<string, string[]>> | null;
}

export interface SchemaTable {
  name: string;
  row_count: number | null;
  columns: string[];
}

export interface SchemaTent {
  tent_id: number;
  tent_name: string;
  db_type: string;
  tables: SchemaTable[];
}

export const DEFAULT_PLAN_LIMITS: PlanLimits = {
  dbs: 1,
  managers: 2,
  tables: 20,
  storage_mb: 50,
};
