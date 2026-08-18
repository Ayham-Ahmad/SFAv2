from ..config import settings
from ..database.models import Company, GeneratedGraphs


def _poll_seconds(value: object) -> int | None:
    try:
        n = int(value) if value else None
    except (TypeError, ValueError):
        n = None
    return None if n is None else max(1, min(n, 3600))

def _company_default_live_seconds(company: Company) -> int:
    s = company.settings if isinstance(company.settings, dict) else {}
    return _poll_seconds(s.get("live_poll_seconds")) or settings.PINNED_GRAPH_POLL_SECONDS

def _generated_graphs_live_poll(g: GeneratedGraphs, company: Company):
    cfg = g.graph_config if isinstance(g.graph_config, dict) else {}
    return _poll_seconds(cfg.get("live_poll_seconds")), _company_default_live_seconds(company)