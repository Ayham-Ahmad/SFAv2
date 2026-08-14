import sentry_sdk
from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ..schemas.interactions import DashboardOut
from . import CompanyCRUD, InteractionCRUD, TentCRUD, UserCRUD
from .model_usage_events import ModelUsageDailyCRUD

logger = logging.getLogger("sfa.dashboard_events")

class Dashboard:

    @staticmethod
    def super_admin_dashboard(db: Session) -> DashboardOut:
        try:
            total_active_users = UserCRUD.get_all_active_count(db)
            total_companies = CompanyCRUD.get_all_count(db)
            total_active_databases = TentCRUD.get_all_active_count(db)
            total_interactions = InteractionCRUD.get_all_count(db)
            total_cost = ModelUsageDailyCRUD.get_total_cost(db)

            return DashboardOut(
                active_users=total_active_users or 0,
                companies=total_companies or 0,
                total_cost=round(total_cost, 2),
                active_databases=total_active_databases or 0,
                total_interactions=total_interactions or 0
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error creating interaction: %s", e)
            raise
