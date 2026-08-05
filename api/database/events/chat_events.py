from sqlalchemy.orm import Session
from sqlalchemy import func, case
from pydantic import BaseModel
from decimal import Decimal, ROUND_HALF_UP
import json
import sentry_sdk
from datetime import datetime, timedelta
from typing import Union, Optional, List, Dict, Any

from ..models import Interaction, ModelConfig, Session, User
from ...utils import to_dict
from ...constants import InteractionStatus, LlmUsageOut
from backend.utils.calculating import compute_cost
from backend.utils.logger import logging

logger = logging.getLogger("sfa.chat_events")


def _pricing_for_model(db: Session, model_name: str) -> Dict[str, Any]:
    """Pricing rates for a model id, with sane zero defaults when the row is
    missing so a stale/renamed model never breaks the usage dashboard."""
    record = db.query(ModelConfig).filter(ModelConfig.model_id == model_name).first()
    if record:
        return {
            "provider": record.provider or "groq",
            "input_price": record.input_price,
            "output_price": record.output_price,
            "input_price_cache_hit": record.input_price_cache_hit,
        }
    return {
        "provider": "groq",
        "input_price": 0.0,
        "output_price": 0.0,
        "input_price_cache_hit": None,
    }


def _aggregate_usage(records, pricing_lookup):
    """Pure aggregation for the usage breakdown dashboard.

    ``records``: iterable of ``(date_str, model_name, tokens_dict)``.
    ``pricing_lookup``: callable model_name -> rates dict with keys provider,
    input_price, output_price, input_price_cache_hit.
    Returns {range, totals, daily, rows}.
    """
    rows_by_key: Dict[tuple, Dict[str, Any]] = {}
    pricing_cache: Dict[str, Dict[str, Any]] = {}

    for date_str, model_name, tokens in records:
        if not isinstance(tokens, dict):
            continue
        p_tokens = int(tokens.get("p_tokens", 0) or 0)
        c_tokens = int(tokens.get("c_tokens", 0) or 0)
        p_cache_hit = int(tokens.get("p_cache_hit", 0) or 0)
        p_cache_miss = int(tokens.get("p_cache_miss", 0) or 0)
        if p_cache_miss == 0:
            p_cache_miss = max(p_tokens - p_cache_hit, 0)
        calls = int(tokens.get("calls", 0) or 0)

        if model_name not in pricing_cache:
            pricing_cache[model_name] = pricing_lookup(model_name)
        rates = pricing_cache[model_name]
        cost = compute_cost(
            rates["provider"],
            p_tokens,
            c_tokens,
            rates["input_price"],
            rates["output_price"],
            prompt_cache_hit_tokens=p_cache_hit,
            input_price_cache_hit=rates["input_price_cache_hit"],
        )

        key = (date_str, model_name)
        agg = rows_by_key.setdefault(key, {
            "date": date_str,
            "model": model_name,
            "provider": rates["provider"],
            "input_cache_hit": 0,
            "input_cache_miss": 0,
            "output": 0,
            "cost": 0.0,
            "calls": 0,
        })
        agg["input_cache_hit"] += p_cache_hit
        agg["input_cache_miss"] += p_cache_miss
        agg["output"] += c_tokens
        agg["cost"] += cost
        agg["calls"] += calls

    rows = [rows_by_key[k] for k in sorted(rows_by_key)]
    daily: Dict[str, Dict[str, Any]] = {}
    totals = {"input_cache_hit": 0, "input_cache_miss": 0, "output": 0,
              "cost": 0.0, "calls": 0}
    for r in rows:
        d = daily.setdefault(r["date"], {
            "date": r["date"],
            "input_cache_hit": 0,
            "input_cache_miss": 0,
            "output": 0,
            "cost": 0.0,
            "calls": 0,
        })
        for key in totals:
            d[key] += r[key]
            totals[key] += r[key]

    return {
        "range": {"from": None, "to": None},
        "totals": totals,
        "daily": [daily[d] for d in sorted(daily)],
        "rows": rows,
    }


def _aggregate_usage_by_model(rows, metrics):
    """Roll the per-date×model ``rows`` from ``_aggregate_usage`` up to one row
    per model for the usage table.

    ``metrics`` maps model_name -> {"rt": [...], "mem": [...], "fb_pos": n,
    "fb_total": n} — response times / memory / feedback live on the Interaction,
    not in the token dict, so they are collected separately.
    """
    agg: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        model = r["model"]
        a = agg.setdefault(model, {
            "model": model,
            "provider": r["provider"],
            "input_cache_hit": 0,
            "input_cache_miss": 0,
            "output": 0,
            "cost": 0.0,
            "calls": 0,
        })
        for key in ("input_cache_hit", "input_cache_miss", "output", "cost", "calls"):
            a[key] += r[key]

    by_model = []
    for model, a in agg.items():
        m = metrics.get(model, {"rt": [], "mem": [], "fb_pos": 0, "fb_total": 0})
        rt, mem = m["rt"], m["mem"]
        a["feedback"] = round((m["fb_pos"] / m["fb_total"]) * 100, 2) if m["fb_total"] > 0 else 0.0
        a["avg_response_time"] = round(sum(rt) / len(rt), 3) if rt else 0.0
        a["avg_memory_usage"] = round(sum(mem) / len(mem), 2) if mem else 0.0
        a["tokens"] = a["input_cache_hit"] + a["input_cache_miss"] + a["output"]
        by_model.append(a)

    by_model.sort(key=lambda x: x["cost"], reverse=True)
    return by_model


class InteractionCRUD:

    @staticmethod
    def create(db: Session, interaction_data: Union[dict, BaseModel]) -> Interaction:
        data = to_dict(interaction_data)
        new_interaction = Interaction(**data)
        try:
            db.add(new_interaction)
            db.commit()
            db.refresh(new_interaction)
            return new_interaction
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error creating interaction: %s", e)
            db.rollback()
            return None

    @staticmethod
    def get_session_history_by_count(db: Session, session_id: int, count: int) -> List[Interaction]:
        return db.query(Interaction)\
            .filter(Interaction.session_id == session_id)\
            .order_by(Interaction.created_at.desc())\
            .limit(count)\
            .all()

    @staticmethod
    def get_entire_session_history(db: Session, session_id: int) -> List[Interaction]:
        return db.query(Interaction)\
            .filter(Interaction.session_id == session_id)\
            .order_by(Interaction.created_at.asc())\
            .all()

    @staticmethod
    def get_entire_user_history(db: Session, user_id: int, cleared_at=None) -> List[Interaction]:
        from ..models import Session as SessionModel
        query = db.query(Interaction)\
            .join(SessionModel, Interaction.session_id == SessionModel.session_id)\
            .filter(SessionModel.user_id == user_id)
        if cleared_at:
            query = query.filter(Interaction.created_at >= cleared_at)
        return query.order_by(Interaction.created_at.asc()).all()

    @staticmethod
    def mark_chat_cleared(db: Session, user_id: int) -> Optional[object]:
        from datetime import datetime, timezone
        from ..models import User
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            user.chat_cleared_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(user)
        return user

    @staticmethod
    def get_llm_usage(db: Session):
        interactions = db.query(Interaction).all()

        model_tokens: Dict[str, Dict[str, int]] = {}
        model_calls: Dict[str, int] = {}
        model_response_times: Dict[str, List[float]] = {}
        model_memory: Dict[str, List[float]] = {}
        model_feedback_pos: Dict[str, int] = {}
        model_feedback_total: Dict[str, int] = {}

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
                if model_name not in model_tokens:
                    model_tokens[model_name] = {"p_tokens": 0, "c_tokens": 0, "total_tokens": 0}
                    model_calls[model_name] = 0
                    model_response_times[model_name] = []
                    model_memory[model_name] = []
                    model_feedback_pos[model_name] = 0
                    model_feedback_total[model_name] = 0

                model_tokens[model_name]["p_tokens"] += tokens.get("p_tokens", 0)
                model_tokens[model_name]["c_tokens"] += tokens.get("c_tokens", 0)
                model_tokens[model_name]["total_tokens"] += tokens.get("total_tokens", 0)
                model_calls[model_name] += tokens.get("calls", 0)

            participating_models = list(mu.keys())
            for model_name in participating_models:
                if i.response_time is not None:
                    model_response_times[model_name].append(i.response_time)
                if i.memory_usage is not None:
                    model_memory[model_name].append(i.memory_usage)
                if i.user_feedback is not None:
                    model_feedback_total[model_name] = model_feedback_total.get(model_name, 0) + 1
                    if i.user_feedback:
                        model_feedback_pos[model_name] = model_feedback_pos.get(model_name, 0) + 1

        usage_stats = {}
        pricing_cache: Dict[str, Dict[str, float]] = {}

        for model_name, tokens in model_tokens.items():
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
            total_cost = compute_cost(
                provider,
                tokens["p_tokens"],
                tokens["c_tokens"],
                rates["input_price"],
                rates["output_price"],
                prompt_cache_hit_tokens=tokens.get("p_cache_hit", 0),
                input_price_cache_hit=rates.get("input_price_cache_hit"),
            )

            rt = model_response_times.get(model_name, [])
            mem = model_memory.get(model_name, [])
            pos = model_feedback_pos.get(model_name, 0)
            total_fb = model_feedback_total.get(model_name, 0)

            usage_stats[model_name] = {
                LlmUsageOut.COST.value: total_cost,
                LlmUsageOut.TOKENS.value: tokens["total_tokens"],
                LlmUsageOut.CALLS.value: model_calls.get(model_name, 0),
                LlmUsageOut.FEEDBACK.value: round((pos / total_fb) * 100, 2) if total_fb > 0 else 0.0,
                LlmUsageOut.ART.value: round(sum(rt) / len(rt), 3) if rt else 0.0,
                LlmUsageOut.AMU.value: round(sum(mem) / len(mem), 2) if mem else 0.0,
                LlmUsageOut.PROVIDER.value: provider,
            }

        return usage_stats

    @staticmethod
    def get_llm_usage_breakdown(db: Session, start_date: Optional[str] = None,
                                end_date: Optional[str] = None):
        """Per-day × per-model LLM usage mirroring the DeepSeek platform usage
        dashboard: input (cache hit), input (cache miss), output, cost, calls.

        ``start_date`` / ``end_date`` are inclusive ``YYYY-MM-DD`` strings (or
        None for no bound). Every model that appeared in a completed interaction
        inside the range is a row, keyed by the UTC day it ran.
        """
        query = db.query(Interaction)
        if start_date:
            query = query.filter(
                Interaction.created_at >= datetime.strptime(start_date, "%Y-%m-%d")
            )
        if end_date:
            query = query.filter(
                Interaction.created_at < (
                    datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
                )
            )
        interactions = query.all()

        records = []
        metrics: Dict[str, Dict[str, Any]] = {}
        for i in interactions:
            mu = i.model_used
            if not mu or not i.created_at:
                continue
            if isinstance(mu, str):
                try:
                    mu = json.loads(mu)
                except (json.JSONDecodeError, TypeError):
                    continue
            date_str = i.created_at.strftime("%Y-%m-%d")
            participating_models = list(mu.keys())
            for model_name, tokens in mu.items():
                if isinstance(tokens, dict):
                    records.append((date_str, model_name, tokens))
            for model_name in participating_models:
                m = metrics.setdefault(model_name, {"rt": [], "mem": [], "fb_pos": 0, "fb_total": 0})
                if i.response_time is not None:
                    m["rt"].append(i.response_time)
                if i.memory_usage is not None:
                    m["mem"].append(i.memory_usage)
                if i.user_feedback is not None:
                    m["fb_total"] += 1
                    if i.user_feedback:
                        m["fb_pos"] += 1

        usage = _aggregate_usage(records, lambda m: _pricing_for_model(db, m))
        usage["by_model"] = _aggregate_usage_by_model(usage["rows"], metrics)
        return usage

    @staticmethod
    def set_feedback(
        db: Session,
        interaction_id: int,
        feedback: bool,
        company_id: int,
    ) -> Optional[Interaction]:
        record = (
            db.query(Interaction)
            .join(Session, Session.session_id == Interaction.session_id)
            .join(User, User.user_id == Session.user_id)
            .filter(
                Interaction.interaction_id == interaction_id,
                User.company_id == company_id,
            )
            .first()
        )
        if record:
            record.user_feedback = feedback
            db.commit()
            db.refresh(record)
        return record

    @staticmethod
    def complete_interaction(
        db: Session,
        interaction_id: int,
        content: Dict[str, Any],
        steps: Dict[str, Any],
        model_used: Dict[str, Any],
        performance_data: Optional[Dict[str, Any]] = None
    ) -> Optional[Interaction]:

        record = db.query(Interaction).filter(Interaction.interaction_id == interaction_id).first()
        if record:
            try:
                record.interaction_content = content
                record.agent_steps = steps
                record.model_used = model_used
                record.status = InteractionStatus.COMPLETED

                if performance_data:
                    for key, value in performance_data.items():
                        if hasattr(record, key):
                            setattr(record, key, value)

                db.commit()
                db.refresh(record)
            except Exception as e:
                db.rollback()
                sentry_sdk.capture_exception(e)
                return None
        return record

    @staticmethod
    def mark_failed(db: Session, interaction_id: int) -> Optional[Interaction]:
        record = db.query(Interaction).filter(Interaction.interaction_id == interaction_id).first()
        if record:
            record.status = InteractionStatus.FAILED
            db.commit()
            db.refresh(record)
        return record
