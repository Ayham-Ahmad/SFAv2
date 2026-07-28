import json
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy.orm import Session
from sqlalchemy import func

from ..models import User, Interaction, Company, TentDatabase, ModelConfig
from ..schemas.interactions import DashboardOut


class Dashboard:

    @staticmethod
    def get_stats(db: Session) -> DashboardOut:

        total_active_users = (
            db.query(func.count(User.user_id))
            .filter(User.is_active.is_(True))
            .scalar()
        )

        total_companies = (
            db.query(func.count(Company.company_id))
            .scalar()
        )

        pricing_cache = {}

        interactions = db.query(Interaction).all()
        total_llm_cost = 0.0
        for i in interactions:
            if not i.model_used:
                continue
            mu = i.model_used
            if isinstance(mu, str):
                try:
                    mu = json.loads(mu)
                except (json.JSONDecodeError, TypeError):
                    continue
            for model_name, tokens in mu.items():
                if model_name not in pricing_cache:
                    record = db.query(ModelConfig).filter(ModelConfig.model_id == model_name).first()
                    if record:
                        pricing_cache[model_name] = {
                            "input_price": record.input_price,
                            "output_price": record.output_price,
                        }
                    else:
                        pricing_cache[model_name] = {"input_price": 0.0, "output_price": 0.0}

                rates = pricing_cache[model_name]
                total_llm_cost += float(
                    Decimal(str(tokens.get("p_tokens", 0))) / Decimal("1000000") * Decimal(str(rates["input_price"]))
                    + Decimal(str(tokens.get("c_tokens", 0))) / Decimal("1000000") * Decimal(str(rates["output_price"]))
                )

        total_active_databases = (
            db.query(func.count(TentDatabase.db_id))
            .filter(TentDatabase.is_active.is_(True))
            .scalar()
        )

        total_interactions = (
            db.query(func.count(Interaction.interaction_id))
            .scalar()
        )

        return DashboardOut(
            active_users=total_active_users or 0,
            companies=total_companies or 0,
            llm_cost=round(total_llm_cost, 2),
            active_databases=total_active_databases or 0,
            total_interactions=total_interactions or 0,
        )
