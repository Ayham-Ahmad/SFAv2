import json

DEFAULT_SIGNATURE_KEYS = (
    "state",
    "message",
    "chart_type",
    "title",
    "labels",
    "datasets",
    "axis_labels",
    "options",
)

CHART_SIGNATURE_KEYS = ("chart_type", "title", "labels", "datasets")


def graph_signature(payload: dict, keys=DEFAULT_SIGNATURE_KEYS) -> str:
    try:
        return json.dumps(
            {k: payload.get(k, "") for k in keys},
            sort_keys=True,
            default=str,
        )
    except (TypeError, ValueError):
        return str(payload)
