import psycopg2
from psycopg2.extras import RealDictCursor
from typing import Dict, Any

import sentry_sdk

from .base import BaseDataManager
from ..utils.responses import create_response
from api.config import settings


class PostgreSQLManager(BaseDataManager):
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.host = self.config.get("HOST") or self.config.get("host")
        self.port = self.config.get("PORT") or self.config.get("port", 5432)
        self.user = self.config.get("USER") or self.config.get("user")

        pwd = self.config.get("PASSWORD") or self.config.get("password")
        self.password = (
            pwd.get_secret_value() if hasattr(pwd, "get_secret_value") else pwd
        )

        self.database = self.config.get("DATABASE") or self.config.get("database")
        self.ssl_mode = self.config.get("SSL_MODE") or self.config.get(
            "ssl_mode", "require"
        )
        self.conn = None

    def _get_connection_params(self):
        return {
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": self.password,
            "dbname": self.database,
            "sslmode": self.ssl_mode,
            "connect_timeout": self.config.get("CONNECT_TIMEOUT")
                or self.config.get("connect_timeout", 15),
        }

    def connect(self) -> bool:
        try:
            if self.conn and not self.conn.closed:
                try:
                    with self.conn.cursor() as cursor:
                        cursor.execute("SELECT 1")
                    return True
                except Exception as e:
                    sentry_sdk.capture_exception(e)
                    self.conn.close()
                    self.conn = None
                    self.is_connected = False

            self.conn = psycopg2.connect(**self._get_connection_params())
            # autocommit is not a libpq/DSN option — it must be set on the
            # connection object after connecting.
            self.conn.autocommit = True
            self.is_connected = True
            return True
        except Exception as e:
            sentry_sdk.capture_exception(e)
            self.is_connected = False
            return False

    def test_connection(self) -> Any:
        try:
            if not self.connect():
                return create_response(
                    success=False, message="Failed to establish connection"
                )

            with self.conn.cursor() as cursor:
                cursor.execute("SELECT version();")
                version = cursor.fetchone()[0]

            return create_response(
                success=True,
                message=f"Connected successfully. Server: {version}",
                data={"version": version},
            )
        except Exception as e:
            return create_response(
                success=False, message="Connection Error", error=str(e)
            )

    from psycopg2.extras import RealDictCursor

    def get_full_schema(self) -> Any:
        if not self.connect():
            return create_response(success=False, message="Postgres disconnected")

        try:
            schema_query = """
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'public'
                ORDER BY table_name;
            """
            with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(schema_query)
                rows = cursor.fetchall()

            schema_map = {}
            for row in rows:
                t_name = row["table_name"]
                if t_name not in schema_map:
                    schema_map[t_name] = {"row_count": 0, "columns": []}

                schema_map[t_name]["columns"].append(
                    f"{row['column_name']}: {row['data_type']}"
                )

            with self.conn.cursor() as cursor:
                for t_name in schema_map.keys():
                    cursor.execute(f'SELECT COUNT(*) FROM "{t_name}"')
                    schema_map[t_name]["row_count"] = cursor.fetchone()[0]

            return create_response(
                success=True,
                data={"total_tables": len(schema_map), "tables": schema_map},
            )
        except Exception as e:
            self.conn.rollback()
            return create_response(
                success=False, message="Postgres Schema Error", error=str(e)
            )

    def execute_query(self, query: str, row_limit: int | None = None) -> Any:
        if not self.connect():
            return create_response(success=False, message="Database disconnected")

        from .readonly import is_read_only_sql
        if not is_read_only_sql(query, dialect="postgres"):
            return create_response(
                success=False, message="Security: Only READ operations allowed."
            )

        try:
            with self.conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(query)

                limit = settings.ROW_LIMIT if row_limit is None else row_limit
                if limit is not None and limit > 0:
                    rows = cursor.fetchmany(limit + 1)
                    truncated = len(rows) > limit
                    rows = rows[:limit]
                else:
                    rows = cursor.fetchall()
                    truncated = False

                data = [dict(row) for row in rows]
                columns = list(data[0].keys()) if data else []

                return create_response(
                    success=True,
                    data={
                        "columns": columns,
                        "rows": data,
                        "row_count": len(data),
                        "truncated": truncated,
                    },
                )
        except Exception as e:
            self.conn.rollback()
            return create_response(
                success=False, message="Query Execution Failed", error=str(e)
            )

    def disconnect(self):
        if self.conn and not self.conn.closed:
            self.conn.close()
        self.is_connected = False
