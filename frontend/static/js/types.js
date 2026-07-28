export const MANAGER_LIMITS = {
    free: 2,
    pro: 10,
    ultra: 50,
};
export const PLAN_LIMITS = {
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
