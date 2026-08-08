from typing import Dict, Any, Optional

import sentry_sdk

from .sqlite_manager import SQLiteManager
from .csv_manager import CSVManager
from .mysql_manager import MySQLManager
from .mongo_manager import MongoManager
from .postgres_manager import PostgreSQLManager
from api.constants import DatabaseType
from ..utils.responses import create_response
from ..utils.logger import logging

logger = logging.getLogger("sfa.datamining")

MANAGERS = {
    DatabaseType.SQLITE: SQLiteManager,
    DatabaseType.CSV: CSVManager,
    DatabaseType.MYSQL: MySQLManager,
    DatabaseType.MONGODB: MongoManager,
    DatabaseType.POSTGRESQL: PostgreSQLManager
}

class DataCollectionManager:

    @staticmethod
    def get_manager(source_type: str):
        logger.debug("get_manager | source_type=%s", source_type)
        return MANAGERS.get(source_type.lower())

    @staticmethod
    def get_supported_types() -> list:
        return [t.value for t in MANAGERS.keys()]

    @staticmethod
    def test_connection(source_type: str, config: Dict) -> Dict[str, Any]:
        logger.debug("test_connection | source_type=%s", source_type)
        manager_class = DataCollectionManager.get_manager(source_type)
        if not manager_class:
            return create_response(False, f"Unsupported data source type: {source_type}")

        manager = manager_class(config)
        try:
            return manager.test_connection()
        finally:
            manager.disconnect()

    @staticmethod
    def connect(source_type: str, config: Dict) -> Optional[Any]:
        logger.debug("connect | source_type=%s", source_type)
        manager_class = DataCollectionManager.get_manager(source_type)
        if not manager_class:
            return None

        manager = manager_class(config)
        if manager.connect():
            return manager
        return None

    @staticmethod
    def get_schema(source_type: str, config: Dict) -> Dict[str, Any]:
        logger.debug("get_schema | source_type=%s", source_type)
        manager_class = DataCollectionManager.get_manager(source_type)
        if not manager_class:
            return create_response(False, "Unsupported type")

        manager = manager_class(config)
        try:
            if not manager.connect():
                return create_response(False, "Failed to connect")

            return manager.get_full_schema()
        except Exception as e:
            sentry_sdk.capture_exception(e)
            return create_response(False, f"Unexpected Error: {str(e)}")
        finally:
            manager.disconnect()

    @staticmethod
    def execute_query(source_type: str, config: Dict, query: str) -> Dict[str, Any]:
        logger.debug("execute_query | source_type=%s", source_type)
        manager_class = DataCollectionManager.get_manager(source_type)
        if not manager_class:
            return create_response(False, "Unsupported type")

        manager = manager_class(config)
        try:
            if not manager.connect():
                return create_response(False, "Failed to connect")

            return manager.execute_query(query)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            return create_response(False, f"Execution Error: {str(e)}")
        finally:
            manager.disconnect()
