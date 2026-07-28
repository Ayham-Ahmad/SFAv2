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
  x_column: string | null;
  x_format: string;
  y_column: string | null;
  y_format: string;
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

export interface CompanyOut {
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

export interface TentOut {
  db_id: number;
  db_name: string;
  db_type: string;
  is_active: boolean;
  is_connected: boolean;
  last_synced: string | null;
  db_created_at: string;
}

export interface ModelUsage {
  cost: number;
  tokens: number;
  calls: number;
  feedback: number;
  avg_response_time: number;
  avg_memory_usage: number;
}

export interface DashboardStatus {
  active_users: number;
  companies: number;
  llm_cost: number;
  active_databases: number;
  total_interactions: number;
}

export const MANAGER_LIMITS: Record<string, number> = {
  free: 2,
  pro: 10,
  ultra: 50,
};

export const PLAN_LIMITS: Record<
  string,
  {
    dbs: number;
    managers: number;
    tables: number;
    storage_mb: number;
    allowed_models: string[];
  }
> = {
  free: {
    dbs: 1,
    managers: 2,
    tables: 20,
    storage_mb: 50,
    allowed_models: ["llama-3.1-8b-instant"],
  },
  pro: {
    dbs: 5,
    managers: 10,
    tables: 100,
    storage_mb: 500,
    allowed_models: [
      "llama-3.1-8b-instant",
      "llama-3.3-70b-versatile",
      "openai/gpt-oss-120b",
    ],
  },
  ultra: {
    dbs: 20,
    managers: 50,
    tables: 1000,
    storage_mb: 5000,
    allowed_models: [
      "llama-3.1-8b-instant",
      "llama-3.3-70b-versatile",
      "openai/gpt-oss-120b",
      "local-llm",
    ],
  },
};
