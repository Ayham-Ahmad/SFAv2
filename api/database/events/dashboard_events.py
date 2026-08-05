import json
from sqlalchemy.orm import Session
from sqlalchemy import func

from ..models import User, Interaction, Company, TentDatabase, ModelConfig
from ..schemas.interactions import DashboardOut
from backend.utils.calculating import compute_cost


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
        total_llm_tokens = 0
        tokens_by_provider: dict[str, int] = {}
        cost_by_provider: dict[str, float] = {}
        calls_by_provider: dict[str, int] = {}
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
                            "input_price_cache_hit": record.input_price_cache_hit,
                            "provider": record.provider or "groq",
                        }
                    else:
                        pricing_cache[model_name] = {
                            "input_price": 0.0,
                            "output_price": 0.0,
                            "input_price_cache_hit": None,
                            "provider": "groq",
                        }

                rates = pricing_cache[model_name]
                provider = rates["provider"]
                p_tokens = tokens.get("p_tokens", 0)
                c_tokens = tokens.get("c_tokens", 0)
                entry_tokens = tokens.get("total_tokens", 0)
                entry_calls = tokens.get("calls", 0)
                entry_cost = compute_cost(
                    provider,
                    p_tokens,
                    c_tokens,
                    rates["input_price"],
                    rates["output_price"],
                    prompt_cache_hit_tokens=tokens.get("p_cache_hit", 0),
                    input_price_cache_hit=rates.get("input_price_cache_hit"),
                )
                total_llm_cost += entry_cost
                total_llm_tokens += entry_tokens
                tokens_by_provider[provider] = tokens_by_provider.get(provider, 0) + entry_tokens
                cost_by_provider[provider] = cost_by_provider.get(provider, 0.0) + entry_cost
                calls_by_provider[provider] = calls_by_provider.get(provider, 0) + entry_calls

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
            total_tokens=total_llm_tokens or 0,
            tokens_by_provider=tokens_by_provider,
            cost_by_provider=cost_by_provider,
            calls_by_provider=calls_by_provider,
        )
