import math
from datetime import datetime, timedelta, timezone

from api.config import settings
from api.constants import CompanyPlan
from api.database.models import Company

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


def get_plan_limits(plan) -> dict:
    return PLAN_LIMITS.get(plan, PLAN_LIMITS[CompanyPlan.FREE])


def get_plan_pricing(plan) -> dict:
    return PLAN_PRICING.get(plan, PLAN_PRICING[CompanyPlan.FREE])


def plan_catalog() -> list:
    return [
        {
            "name": plan.value,
            "limits": get_plan_limits(plan),
            "price_monthly": get_plan_pricing(plan)["monthly"],
            "price_yearly": get_plan_pricing(plan)["yearly"],
        }
        for plan in (CompanyPlan.FREE, CompanyPlan.PRO, CompanyPlan.ULTRA)
    ]


def company_over_limits(company) -> list[str]:
    "Just append the limits the the user exceeded to the limit warning message"
    limits = get_plan_limits(company.plan)
    violations = []
    databases = int(company.databases_count or 0)
    if databases > limits["dbs"]:
        violations.append(f"{databases}/{limits['dbs']} databases")
    managers = int(company.managers_count or 0)
    if managers > limits["managers"]:
        violations.append(f"{managers}/{limits['managers']} managers")
    tables = int(company.total_tables_count or 0)
    if tables > limits["tables"]:
        violations.append(f"{tables}/{limits['tables']} tables")
    storage = float(company.total_storage_mb or 0.0)
    if storage > limits["storage_mb"]:
        violations.append(f"{round(storage, 2)}MB/{limits['storage_mb']}MB storage")
    return violations


def plan_grace_deadline(company: Company) -> datetime | None:
    "just get on which date the grace will finish"
    started = company.plan_grace_started_at or None
    if not started:
        return None
    return started + timedelta(days=settings.PLAN_GRACE_DAYS)


def plan_grace_days_left(company: Company, now: datetime | None = None) -> float | None:
    """Days until the grace period ends"""
    deadline = plan_grace_deadline(company)
    if deadline is None:
        return None
    now = now or datetime.now(timezone.utc)
    return round((deadline - now).total_seconds() / 86400.0, 2)


def plan_block_message(company, violations: list[str] | None = None) -> str:
    "just the blocking message that appears on the graphs and so on"
    if violations is None:
        violations = company_over_limits(company)
    return (
        f"Chat is blocked, your company is over its {company.plan} plan "
        f"limits: {', '.join(violations)}. Upgrade the plan or reduce usage "
        "below the limits to re-enable chat."
    )


def plan_warning_message(company, violations: list[str], days_left: float) -> str:
    """Warning shown during the grace period, with the remaining days."""
    days = max(1, math.ceil(days_left))
    unit = "day" if days == 1 else "days"
    return (
        f"Your company is over its {company.plan} plan limits: "
        f"{', '.join(violations)}. You have {days} {unit} to upgrade the plan "
        "or reduce usage below the limits — chat is blocked after that."
    )


def plan_status(company, now: datetime | None = None) -> dict:
    "return a message if the user exceeded the limit, and inject the details in it"
    violations = company_over_limits(company)
    days_left = plan_grace_days_left(company, now) if violations else None
    grace_expired = bool(violations and days_left is not None and days_left <= 0)

    if not violations:
        message = None
    elif grace_expired:
        message = plan_block_message(company, violations)
    else:
        remaining = (
            days_left if days_left is not None else float(settings.PLAN_GRACE_DAYS)
        )
        message = plan_warning_message(company, violations, remaining)

    return {
        "over_limits": bool(violations),
        "blocked": grace_expired,
        "message": message,
    }
