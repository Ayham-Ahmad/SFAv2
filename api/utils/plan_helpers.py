from ..database.models import Company
from ..plans import plan_status


def company_plan_notice(company: Company) -> str | None:
    state = plan_status(company)
    return state["message"] if state["blocked"] else None
