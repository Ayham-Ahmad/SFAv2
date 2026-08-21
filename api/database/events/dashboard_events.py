import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable

import sentry_sdk
from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ...utils.chart_helpers import error_chart, materialize_graph, serialize_fresh
from ...utils.graph_signature import graph_signature
from ...utils.json_coercion import _json_safe
from ...utils.live_refresh_interval import _company_default_live_seconds, _poll_seconds
from ...utils.pinned_graph_helpers import materialize_pinned_graphs
from ...utils.plan_helpers import company_plan_notice
from ..models import Company
from ..schemas.interactions import DashboardOut
from . import (
    CompanyCRUD,
    GraphsCRUD,
    InteractionCRUD,
    TentCRUD,
    UserCRUD,
)
from .model_usage_events import ModelUsageDailyCRUD

logger = logging.getLogger("sfa.dashboard_events")


def _live_graph_interval(graph: dict, fallback: int) -> int:
    """Read the effective live-poll interval for a single graph dict."""
    ov = graph.get("live_poll_seconds")
    default = graph.get("live_poll_default", fallback)
    return _poll_seconds(ov) if ov else max(1, default)


async def _live_stream(
    materialize_fn: Callable[[], Awaitable[list[dict]]],
    *,
    default_interval: int,
) -> AsyncIterator[dict | None]:
    last_signatures: dict[str, str] = {}
    last_plan_notice: str | None = None
    last_push: dict[str, float] = {}
    sleep_interval = default_interval

    while True:
        try:
            graphs = await materialize_fn()
            notice = graphs[0].get("plan_notice") if graphs else None
            if notice != last_plan_notice:
                last_plan_notice = notice
                last_signatures = {}

            now = time.monotonic()
            intervals = []
            for graph in graphs:
                graph_id = str(graph.get("graph_id", ""))
                interval = _live_graph_interval(graph, default_interval)
                intervals.append(interval)
                if now - last_push.get(graph_id, now - interval) < interval:
                    continue
                sig = graph_signature(graph)
                if last_signatures.get(graph_id) != sig:
                    last_signatures[graph_id] = sig
                    last_push[graph_id] = now
                    yield {"type": "graph_update", **graph}
            sleep_interval = min(intervals) if intervals else default_interval
        except Exception:
            logger.exception("_live_stream | iteration failed")
        yield None
        await asyncio.sleep(sleep_interval)


class Dashboard:

    # ── Super-admin ─────────────────────────────────────────────────────────────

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
            logger.error("Error building superadmin dashboard: %s", e)
            raise

    # ── Session graphs ──────────────────────────────────────────────────────────

    @staticmethod
    async def refresh_all_graphs(
        db: Session, company: Company, user_id: int, *, graph_id: int | None = None,
    ) -> list[dict]:
        """ just a method to refresh the generated graphs, one or all depends on the graph id appearance"""
        if graph_id:
            g = GraphsCRUD.get_by_id(db, graph_id, user_id)
            graphs = [g] if g else []
        else:
            graphs = GraphsCRUD.get_graphs_by_user(db, user_id)
        notice = company_plan_notice(company)
        flattened = []
        for g in graphs:
            try:
                chart = await materialize_graph(db, company, g)
            except Exception:
                logger.exception("session_graph.materialize | graph_id=%s", g.graph_id)
                title = (g.graph_config or {}).get("title", "") if isinstance(g.graph_config, dict) else ""
                chart = error_chart(g, f"Could not load graph: {title}" if title else "Could not load this graph — the source database may be disconnected.")
            if chart is not None:
                flattened.append(serialize_fresh(g, chart, notice, company))
        return flattened

    # ── Pinned graphs ───────────────────────────────────────────────────────────

    @staticmethod
    async def _prepare_pinned_graphs(db: Session, company: Company) -> list[dict]:
        """Materialize (refresh the data inside the graph) both pinned graphs"""
        graphs = await materialize_pinned_graphs(db, company)
        notice = company_plan_notice(company)
        default = _company_default_live_seconds(company)
        s = company.settings if isinstance(company.settings, dict) else {}
        for idx, g in enumerate(graphs, 1):
            config = s.get(f"graph_config_{idx}")
            g["plan_notice"] = notice
            g["live_poll_default"] = default
            g["live_poll_seconds"] = (
                _poll_seconds(config.get("live_poll_seconds"))
                if isinstance(config, dict) else None
            )
        return graphs

    @staticmethod
    async def pinned_graphs(db: Session, company: Company) -> list[dict]:
        return [_json_safe(g) for g in await Dashboard._prepare_pinned_graphs(db, company)]

    @staticmethod
    async def pinned_graphs_live(db: Session, company: Company) -> AsyncIterator[dict | None]:
        default = _company_default_live_seconds(company)
        async for frame in _live_stream(
            lambda: Dashboard._prepare_pinned_graphs(db, company),
            default_interval=default,
        ):
            yield frame

    # ── Session graphs live ────────────────────────────────────────────────────

    @staticmethod
    async def session_graphs_live(
        db: Session, company: Company, user_id: int,
    ) -> AsyncIterator[dict | None]:
        default = _company_default_live_seconds(company)
        async for frame in _live_stream(
            lambda: Dashboard.refresh_all_graphs(db, company, user_id),
            default_interval=default,
        ):
            yield frame
