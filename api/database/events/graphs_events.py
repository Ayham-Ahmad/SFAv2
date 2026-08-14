import sentry_sdk
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.utils.logger import logging

from ...utils import to_dict
from ..models import GeneratedGraphs

logger = logging.getLogger("sfa.graphs_events")


class GraphsCRUD:

    @staticmethod
    def create(db: Session, graph_data: dict | BaseModel, user_id: int) -> GeneratedGraphs | None:
        data = to_dict(graph_data)

        prov = data.get("provenance") or {}

        new_graph = GeneratedGraphs(
            graph_config=data,
            tent_id=prov.get("tent_id"),
            tables=prov.get("tables"),
            columns=prov.get("columns"),
            source_type=prov.get("source_type"),
            source_query=prov.get("source_query"),
            source_expression=prov.get("source_expression"),
            user_id=user_id,
        )
        try:
            db.add(new_graph)
            db.commit()
            db.refresh(new_graph)
            return new_graph
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error creating graph: %s", e)
            db.rollback()
            return None

    @staticmethod
    def get_graphs_by_user(db: Session, user_id: int) -> list[GeneratedGraphs]:
        return (
            db.query(GeneratedGraphs)
            .filter(GeneratedGraphs.user_id == user_id)
            .order_by(GeneratedGraphs.created_at.desc())
            .all()
        )

    @staticmethod
    def delete(db: Session, graph_id: int, user_id: int) -> bool:
        graph = (
            db.query(GeneratedGraphs)
            .filter(GeneratedGraphs.graph_id == graph_id, GeneratedGraphs.user_id == user_id)
            .first()
        )
        if not graph:
            return False
        db.delete(graph)
        db.commit()
        return True

    @staticmethod
    def delete_all_by_user(db: Session, user_id: int):
        db.query(GeneratedGraphs).filter(GeneratedGraphs.user_id == user_id).delete()
        db.commit()
