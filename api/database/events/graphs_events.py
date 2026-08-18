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
    def _extract_tables_and_columns(prov: dict) -> tuple[list[str], list[str]]:
        tables: list[str] = []
        columns: list[str] = []
        for entry in prov.get("sources") or []:
            for t in entry.get("tables") or []:
                if t not in tables:
                    tables.append(t)
            for c in entry.get("columns") or []:
                if c not in columns:
                    columns.append(c)
                    
        return tables, columns

    @staticmethod
    def create(db: Session, graph_data: dict | BaseModel, user_id: int) -> GeneratedGraphs | None:
        data = to_dict(graph_data)

        prov = data.get("provenance") or {}
        template = data.get("config")
        source = data.get("source")
        if not source or not template:
            return None
        
        tables, columns = GraphsCRUD._extract_tables_and_columns(prov)

        new_graph = GeneratedGraphs(
            graph_config=template,
            source=source,
            tables=tables or None,
            columns=columns or None,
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
    def get_by_id(db: Session, graph_id: int, user_id: int) -> GeneratedGraphs | None:
        return (
            db.query(GeneratedGraphs)
            .filter(GeneratedGraphs.graph_id == graph_id, GeneratedGraphs.user_id == user_id)
            .first()
        )

    @staticmethod
    def get_graphs_by_user(db: Session, user_id: int) -> list[GeneratedGraphs]:
        return (
            db.query(GeneratedGraphs)
            .filter(GeneratedGraphs.user_id == user_id)
            .order_by(GeneratedGraphs.created_at.desc())
            .all()
        )

    @staticmethod
    def update_live_interval(db: Session, graph_id: int, user_id: int, seconds: int | None) -> GeneratedGraphs | None:
        graph = GraphsCRUD.get_by_id(db, graph_id, user_id)
        
        if not graph:
            return None
        
        config = dict(graph.graph_config or {})
        
        if seconds is None:
            config.pop("live_poll_seconds", None)
        else:
            config["live_poll_seconds"] = seconds
            
        graph.graph_config = config
        
        try:
            db.commit()
            return graph
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error updating graph live interval: %s", e)
            db.rollback()
            return None

    @staticmethod
    def delete(db: Session, graph_id: int, user_id: int) -> bool:
        graph = (
            db.query(GeneratedGraphs)
            .filter(GeneratedGraphs.graph_id == graph_id, GeneratedGraphs.user_id == user_id)
            .first()
        )
        if not graph:
            return False
        try: 
            db.delete(graph)
            db.commit()
            return True
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error deleting graph: %s", e)
            db.rollback()
            return False
            
    @staticmethod
    def delete_all_by_user(db: Session, user_id: int) -> bool:
        graphs = db.query(GeneratedGraphs).filter(GeneratedGraphs.user_id == user_id).all()
        if not graphs:
            return True
        try:
            for graph in graphs:
                db.delete(graph)
            db.commit()
            return True
        except SQLAlchemyError as e:
            sentry_sdk.capture_exception(e)
            logger.error("Error deleting all graphs: %s", e)
            db.rollback()
            return False
