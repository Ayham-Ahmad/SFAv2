import json
from datetime import datetime
from decimal import Decimal
from typing import Dict, Any, Optional
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure
from bson import ObjectId, Decimal128

import sentry_sdk

from .base import BaseDataManager
from .mongo_safety import mongo_filter_error, mongo_pipeline_error
from ..utils.responses import create_response
from api.config import settings


def _bson_to_plain(value: Any) -> Any:
    """Recursively convert BSON documents into plain JSON-safe Python values.

    json_util round-trips would wrap BSON types in extended-JSON dicts like
    ``{"$date": "..."}`` and ``{"$numberDecimal": "..."}``, which then leak
    into run_sql results and charts. Map them to the native JSON types
    instead: datetime -> ISO string, Decimal128 -> float, ObjectId -> string.
    """
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal128):
        try:
            return float(value.to_decimal())
        except (ValueError, TypeError, OverflowError):
            return str(value.to_decimal())
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        # Unwrap single-key extended-JSON wrappers produced by aggregation
        # pipelines or other drivers before recursing.
        if len(value) == 1:
            if "$date" in value:
                return _bson_to_plain(value["$date"])
            if "$numberDecimal" in value:
                try:
                    return float(value["$numberDecimal"])
                except ValueError:
                    return value["$numberDecimal"]
            if "$numberLong" in value:
                return _bson_to_plain(value["$numberLong"])
        return {k: _bson_to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_bson_to_plain(v) for v in value]
    return value


class MongoManager(BaseDataManager):
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.uri = self.config.get("URI") or self.config.get("uri")
        self.host = self.config.get("HOST") or self.config.get("host")
        self.port = int(self.config.get("PORT") or self.config.get("port", 27017))
        self.user = self.config.get("USER") or self.config.get("user")

        pwd = self.config.get("PASSWORD") or self.config.get("password")
        self.password = (
            pwd.get_secret_value() if hasattr(pwd, "get_secret_value") else pwd
        )

        self.database_name = self.config.get("DATABASE") or self.config.get("database")
        self.timeout = int(self.config.get("SERVER_SELECTION_TIMEOUT_MS", 5000))

        self.client: Optional[MongoClient] = None
        self.db = None

    def connect(self) -> bool:
        if self.client:
            try:
                self.client.admin.command("ping")
                self.db = self.client[self.database_name]
                self.is_connected = True
                return True
            except Exception as e:
                sentry_sdk.capture_exception(e)
                self.is_connected = False
                self.disconnect()
                return False

        try:
            common_opts = {
                "serverSelectionTimeoutMS": self.timeout,
                "connectTimeoutMS": 5000,
                "connect": False,
                "heartbeatFrequencyMS": 999999999,
            }
            if self.uri:
                self.client = MongoClient(self.uri, **common_opts)
            else:
                auth_part = ""
                if self.user and self.password:
                    auth_part = f"{self.user}:{self.password}@"

                host_str = self.host or "localhost"
                connection_str = f"mongodb://{auth_part}{host_str}:{self.port}/"
                self.client = MongoClient(connection_str, **common_opts)

            self.client.admin.command("ping")
            self.db = self.client[self.database_name]
            self.is_connected = True
            return True

        except ConnectionFailure:
            self.disconnect()
            return False
        except Exception as e:
            sentry_sdk.capture_exception(e)
            self.disconnect()
            return False

    def test_connection(self) -> Any:
        try:
            if not self.connect():
                return create_response(
                    success=False, message="Failed to reach MongoDB server"
                )

            server_info = self.client.server_info()
            return create_response(
                success=True,
                message=f"Connected to MongoDB version {server_info.get('version')}",
                data={"version": server_info.get("version")},
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            return create_response(
                success=False, message="Connection Error", error=str(e)
            )

    def get_full_schema(self) -> Any:
        if not self.connect():
            return create_response(success=False, message="Database disconnected")

        try:
            collections = self.db.list_collection_names()
            schema_map = {}

            for col_name in collections:
                sample_doc = self.db[col_name].find_one()
                columns = []

                if sample_doc:
                    for key, value in sample_doc.items():
                        if key == "_id":
                            col_type = "ObjectId"
                        else:
                            col_type = type(value).__name__

                        columns.append(f"{key}: {col_type}")

                row_count = self.db[col_name].estimated_document_count()

                schema_map[col_name] = {"row_count": row_count, "columns": columns}

            return create_response(
                success=True,
                data={"total_tables": len(collections), "tables": schema_map},
            )

        except Exception as e:
            sentry_sdk.capture_exception(e)
            return create_response(
                success=False, message="MongoDB Schema Extraction Failed", error=str(e)
            )

    def execute_query(self, query: str, row_limit: int | None = None) -> Any:
        if not self.connect():
            return create_response(success=False, message="Database disconnected")

        try:
            try:
                query_dict = json.loads(query)
            except json.JSONDecodeError:
                return create_response(
                    success=False,
                    message="Invalid JSON format. Mongo queries must be JSON.",
                )

            target_collection = query_dict.get("collection")
            if not target_collection:
                return create_response(
                    success=False, message="Missing 'collection' key in query JSON."
                )

            operation = query_dict.get("operation", "find")
            db_filter = query_dict.get("filter", {})

            if not isinstance(db_filter, dict):
                return create_response(
                    success=False, message="Invalid 'filter': must be a JSON object."
                )

            filter_error = mongo_filter_error(db_filter)
            if filter_error:
                return create_response(
                    success=False, message=f"Security: {filter_error}"
                )

            if operation == "count":
                count = self.db[target_collection].count_documents(db_filter)
                return create_response(
                    success=True,
                    data={
                        "columns": ["total"],
                        "rows": [{"total": count}],
                        "row_count": 1,
                    },
                )

            if operation == "distinct":
                key = query_dict.get("key")
                if not isinstance(key, str) or not key or key.startswith("$"):
                    return create_response(
                        success=False,
                        message="Operation 'distinct' requires a plain 'key' field name.",
                    )
                values = self.db[target_collection].distinct(key, db_filter)
                rows = [{key: _bson_to_plain(value)} for value in values]
                return create_response(
                    success=True,
                    data={
                        "columns": [key],
                        "rows": rows,
                        "row_count": len(rows),
                    },
                )

            if operation == "aggregate":
                pipeline = query_dict.get("pipeline")
                if not isinstance(pipeline, list):
                    return create_response(
                        success=False,
                        message="Operation 'aggregate' requires a 'pipeline' list of stages.",
                    )
                pipeline_error = mongo_pipeline_error(pipeline)
                if pipeline_error:
                    return create_response(
                        success=False, message=f"Security: {pipeline_error}"
                    )
                cap = row_limit if (row_limit is not None and row_limit > 0) else settings.AGGREGATE_ROW_LIMIT
                limit = int(query_dict.get("limit", cap))
                limit = max(1, min(limit, cap))
                cursor = self.db[target_collection].aggregate(pipeline)
                rows = [_bson_to_plain(doc) for doc in cursor]
                truncated = len(rows) > limit
                rows = rows[:limit]
                columns = list(rows[0].keys()) if rows else []
                return create_response(
                    success=True,
                    data={
                        "columns": columns,
                        "rows": rows,
                        "row_count": len(rows),
                        "truncated": truncated,
                    },
                )

            cap = row_limit if (row_limit is not None and row_limit > 0) else settings.ROW_LIMIT
            limit = int(query_dict.get("limit", cap))
            limit = max(1, min(limit, cap))
            cursor = self.db[target_collection].find(db_filter, {"_id": 0}).limit(limit)

            rows = [_bson_to_plain(doc) for doc in cursor]
            columns = list(rows[0].keys()) if rows else []

            return create_response(
                success=True,
                data={"columns": columns, "rows": rows, "row_count": len(rows)},
            )

        except Exception as e:
            sentry_sdk.capture_exception(e)
            return create_response(
                success=False, message="Query Execution Failed", error=str(e)
            )

    def disconnect(self):
        if self.client:
            self.client.close()
            self.client = None
        self.is_connected = False
