from datetime import datetime

import sentry_sdk
from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from backend.utils.calculating import compute_cost
from backend.utils.logger import logging

from ...utils import to_dict
from ...utils.usage_helpers import (
    _parse_model_usage,
    get_avg_memory_usage,
    get_avg_positive_feedback,
    get_avg_response_time,
)
from ..models import ModelConfig, ModelUsageDaily
from ..schemas.interactions import ModelUsageOut, UsageBreakdownOut
from .model_events import ModelConfigCRUD

logger = logging.getLogger("sfa.model_usage_events")


class ModelUsageDailyCRUD:

    @staticmethod
    def _resolve_config_record(db: Session, model_id: str) -> ModelConfig | None:
        """Return the model configuration for ``model_id`` or ``None`` when the
        model is not configured."""
        return ModelConfigCRUD.get_by_model_id(db, model_id)

    @staticmethod
    def _upsert_row(db: Session, usage_date: str, model_id: str, **deltas) -> None:
        """Atomically insert the daily row for ``(usage_date, model_id)`` or
        accumulate ``deltas`` into it.

        ``INSERT ... ON CONFLICT DO UPDATE`` is one atomic statement, so two
        interactions finishing at the same instant can never race into
        duplicate rows (``uq_model_usage_daily_per_date_model``) or lose
        usage. ``coalesce`` guards against a legacy row holding NULLs.
        """
        stmt = sqlite_insert(ModelUsageDaily).values(
            usage_date=usage_date, model_id=model_id, **deltas
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["usage_date", "model_id"],
            set_={
                col: func.coalesce(getattr(ModelUsageDaily, col), 0)
                + getattr(stmt.excluded, col)
                for col in deltas
            },
        )
        db.execute(stmt)

    @staticmethod
    def record_usage(db: Session, interaction) -> None:
        """Accumulate one completed interaction's token/cost/call usage plus its
        response-time and memory-usage metrics into the daily usage table.

        This is the ONLY place new usage enters ``model_usage_daily``, so the
        dashboard never has to re-scan the interactions table again.
        """
        model_usage = _parse_model_usage(interaction)
        if not model_usage or interaction.created_at is None:
            return
        usage_date = interaction.created_at.strftime("%Y-%m-%d")
        response_time = interaction.response_time
        memory_usage_mb = interaction.memory_usage
        try:
            for raw_model_id, counts in model_usage.items():
                if not isinstance(counts, dict):
                    continue
                config = ModelUsageDailyCRUD._resolve_config_record(db, raw_model_id)
                if config is None:
                    continue
                prompt_tokens = int(counts.get("p_tokens", 0) or 0)
                completion_tokens = int(counts.get("c_tokens", 0) or 0)
                prompt_cache_hit = int(counts.get("p_cache_hit", 0) or 0)
                prompt_cache_miss = int(counts.get("p_cache_miss", 0) or 0)
                if prompt_cache_miss == 0:
                    prompt_cache_miss = max(prompt_tokens - prompt_cache_hit, 0)
                api_calls = int(counts.get("calls", 0) or 0)
                cost = compute_cost(
                    config.provider or "groq",
                    prompt_tokens,
                    completion_tokens,
                    config.input_price or 0.0,
                    config.output_price or 0.0,
                    prompt_cache_hit_tokens=prompt_cache_hit,
                    input_price_cache_hit=config.input_price_cache_hit,
                )
                ModelUsageDailyCRUD._upsert_row(
                    db,
                    usage_date,
                    config.model_id,
                    input_cache_hit_tokens=prompt_cache_hit,
                    input_cache_miss_tokens=prompt_cache_miss,
                    output_tokens=completion_tokens,
                    cost=cost,
                    api_calls=api_calls,
                    response_time_sum=response_time if response_time is not None else 0,
                    response_time_count=1 if response_time is not None else 0,
                    memory_usage_sum=memory_usage_mb if memory_usage_mb is not None else 0,
                    memory_usage_count=1 if memory_usage_mb is not None else 0,
                )
            db.commit()
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("Error recording model usage: %s", e)

    @staticmethod
    def record_feedback(db: Session, interaction, feedback: bool) -> None:
        """Accumulate user feedback for every model used by an interaction into
        its daily usage row (matches how the old breakdown attributed feedback
        per model)."""
        model_usage = _parse_model_usage(interaction)
        if not model_usage or interaction.created_at is None:
            return
        usage_date = interaction.created_at.strftime("%Y-%m-%d")
        try:
            for raw_model_id in model_usage:
                config = ModelUsageDailyCRUD._resolve_config_record(db, raw_model_id)
                if config is None:
                    continue
                ModelUsageDailyCRUD._upsert_row(
                    db,
                    usage_date,
                    config.model_id,
                    feedback_total=1,
                    feedback_positive=1 if feedback else 0,
                )
            db.commit()
        except Exception as e:
            sentry_sdk.capture_exception(e)
            db.rollback()
            logger.error("Error recording model feedback: %s", e)

    @staticmethod
    def _validate_date(value: str, label: str) -> None:
        try:
            datetime.strptime(value, "%Y-%m-%d")  # noqa: DTZ007
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid {label}. Expected format YYYY-MM-DD.",
            )

    @staticmethod
    def _filtered_query(
        db: Session,
        model_id: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ):
        query = db.query(ModelUsageDaily)
        if model_id:
            query = query.filter(ModelUsageDaily.model_id == model_id)
        if start_date:
            ModelUsageDailyCRUD._validate_date(start_date, "start_date")
            query = query.filter(ModelUsageDaily.usage_date >= start_date)
        if end_date:
            ModelUsageDailyCRUD._validate_date(end_date, "end_date")
            query = query.filter(ModelUsageDaily.usage_date <= end_date)
        return query

    @staticmethod
    def get_total_cost(db: Session) -> float:
        return db.query(func.coalesce(func.sum(ModelUsageDaily.cost), 0.0)).scalar()

    @staticmethod
    def get_totals(
        db: Session, start_date: str | None = None, end_date: str | None = None
    ) -> dict:
        """Aggregate usage totals over an inclusive date range."""
        totals = {
            "input_cache_hit": 0,
            "input_cache_miss": 0,
            "output": 0,
            "cost": 0.0,
            "calls": 0,
        }
        for row in ModelUsageDailyCRUD._filtered_query(
            db, start_date=start_date, end_date=end_date
        ).all():
            totals["input_cache_hit"] += row.input_cache_hit_tokens
            totals["input_cache_miss"] += row.input_cache_miss_tokens
            totals["output"] += row.output_tokens
            totals["cost"] += row.cost or 0.0
            totals["calls"] += row.api_calls
        return totals

    @staticmethod
    def get_daily(
        db: Session, start_date: str | None = None, end_date: str | None = None
    ) -> list[dict]:
        """Aggregate usage per day over an inclusive date range (sorted by date)."""
        daily_agg: dict[str, dict] = {}
        for row in ModelUsageDailyCRUD._filtered_query(
            db, start_date=start_date, end_date=end_date
        ).all():
            day = daily_agg.setdefault(
                row.usage_date,
                {
                    "date": row.usage_date,
                    "input_cache_hit": 0,
                    "input_cache_miss": 0,
                    "output": 0,
                    "cost": 0.0,
                    "calls": 0,
                },
            )
            day["input_cache_hit"] += row.input_cache_hit_tokens
            day["input_cache_miss"] += row.input_cache_miss_tokens
            day["output"] += row.output_tokens
            day["cost"] += row.cost or 0.0
            day["calls"] += row.api_calls
        return [daily_agg[d] for d in sorted(daily_agg)]

    @staticmethod
    def get_model_ids(
        db: Session, start_date: str | None = None, end_date: str | None = None
    ) -> list[str]:
        """Return the distinct model ids present within an inclusive date range."""
        query = ModelUsageDailyCRUD._filtered_query(
            db, start_date=start_date, end_date=end_date
        )
        return [mid for (mid,) in query.with_entities(ModelUsageDaily.model_id).distinct().all()]

    @staticmethod
    def get_usage_by_id(
        db: Session,
        model_id: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> ModelUsageOut:
        """Return aggregated usage for a single model over an inclusive date range.

        Includes the raw sums/counts plus the derived averages computed via the
        ``api/utils/usage_helpers`` helpers.
        """
        query = ModelUsageDailyCRUD._filtered_query(
            db, model_id=model_id, start_date=start_date, end_date=end_date
        )

        rows = query.all()

        usage = ModelUsageOut(
            model=model_id,
            input_cache_hit=0,
            input_cache_miss=0,
            output=0,
            cost=0.0,
            calls=0,
            response_time_sum=0.0,
            response_time_count=0,
            memory_usage_sum=0.0,
            memory_usage_count=0,
            feedback_positive=0,
            feedback_total=0,
            avg_response_time=0.0,
            avg_memory_usage=0.0,
            feedback=0.0,
        )
        for row in rows:
            usage.input_cache_hit += row.input_cache_hit_tokens
            usage.input_cache_miss += row.input_cache_miss_tokens
            usage.output += row.output_tokens
            usage.cost += row.cost or 0.0
            usage.calls += row.api_calls
            usage.response_time_sum += row.response_time_sum or 0.0
            usage.response_time_count += row.response_time_count or 0
            usage.memory_usage_sum += row.memory_usage_sum or 0.0
            usage.memory_usage_count += row.memory_usage_count or 0
            usage.feedback_positive += row.feedback_positive or 0
            usage.feedback_total += row.feedback_total or 0

        usage.avg_response_time = get_avg_response_time(
            usage.response_time_sum, usage.response_time_count
        )
        usage.avg_memory_usage = get_avg_memory_usage(
            usage.memory_usage_sum, usage.memory_usage_count
        )
        usage.feedback = get_avg_positive_feedback(
            usage.feedback_positive, usage.feedback_total
        )
        return usage

    @staticmethod
    def get_models_usage_by_range(
        db: Session, start_date: str | None = None, end_date: str | None = None
    ) -> list[dict]:
        """Return per-model usage over an inclusive date range, sorted by cost desc."""
        by_model = []
        for model_id in ModelUsageDailyCRUD.get_model_ids(db, start_date, end_date):
            usage = to_dict(
                ModelUsageDailyCRUD.get_usage_by_id(db, model_id, start_date, end_date)
            )
            usage["tokens"] = (
                usage["input_cache_hit"] + usage["input_cache_miss"] + usage["output"]
            )
            usage.pop("response_time_sum", None)
            usage.pop("response_time_count", None)
            usage.pop("memory_usage_sum", None)
            usage.pop("memory_usage_count", None)
            usage.pop("feedback_positive", None)
            usage.pop("feedback_total", None)
            by_model.append(usage)

        by_model.sort(key=lambda x: x["cost"], reverse=True)
        return by_model

    @staticmethod
    def get_llm_usage_breakdown(
        db: Session, start_date: str | None = None, end_date: str | None = None
    ) -> UsageBreakdownOut:
        """Full usage-page payload: totals (cards), daily (chart) and per-model
        rows (table) over an inclusive date range."""
        try:
            cards = ModelUsageDailyCRUD.get_totals(db, start_date, end_date)
            usage_graph = ModelUsageDailyCRUD.get_daily(db, start_date, end_date)
            models_table = ModelUsageDailyCRUD.get_models_usage_by_range(
                db, start_date, end_date
            )

            return UsageBreakdownOut(
                totals=cards,
                daily=usage_graph,
                by_model=models_table,
            )
        except HTTPException:
            raise
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise
