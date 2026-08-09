from api.constants import CompanyPlan

PLAN_LIMITS = {
    CompanyPlan.FREE: {
        "dbs": 1,
        "managers": 2,
        "tables": 20,
        "storage_mb": 50,
    },
    CompanyPlan.PRO: {
        "dbs": 5,
        "managers": 10,
        "tables": 100,
        "storage_mb": 500,
    },
    CompanyPlan.ULTRA: {
        "dbs": 20,
        "managers": 50,
        "tables": 1000,
        "storage_mb": 5000,
    },
}

PLAN_PRICING = {
    CompanyPlan.FREE: {"monthly": 0, "yearly": 0},
    CompanyPlan.PRO: {"monthly": 29, "yearly": 278},
    CompanyPlan.ULTRA: {"monthly": 99, "yearly": 950},
}
