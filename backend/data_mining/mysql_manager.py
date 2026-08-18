import mysql.connector
from mysql.connector import Error
from typing import Dict, Any

import sentry_sdk

from .base import BaseDataManager
from ..utils.responses import create_response
from api.config import settings


class MySQLManager(BaseDataManager):
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.host = self.config.get("HOST")
        self.port = int(self.config.get("PORT", 3306))
        self.user = self.config.get("USER")

        pwd = self.config.get("PASSWORD")
        self.password = (
            pwd.get_secret_value() if hasattr(pwd, "get_secret_value") else pwd
        )

        self.database = self.config.get("DATABASE")
        self.charset = self.config.get("CHARSET", "utf8mb4")
        self.connect_timeout = int(self.config.get("CONNECT_TIMEOUT", 10))
        self.conn = None

    def _get_connection_params(self) -> Dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": self.password,
            "database": self.database,
            "charset": self.charset,
            "connect_timeout": self.connect_timeout,
            "consume_results": True,
            "autocommit": True,
        }

    def connect(self) -> bool:
        if self.conn is not None:
            try:
                if self.conn.is_connected():
                    cursor = self.conn.cursor()
                    cursor.execute("SELECT 1")
                    cursor.close()
                    return True
            except Error:
                pass
            try:
                self.conn.close()
            except Error:
                pass
            self.conn = None
            self.is_connected = False

        try:
            self.conn = mysql.connector.connect(**self._get_connection_params())
            self.is_connected = self.conn.is_connected()
            return self.is_connected
        except Error as e:
            self.is_connected = False
            return False

    def test_connection(self) -> Any:
        try:
            if not self.connect():
                return create_response(
                    success=False, message="Failed to reach MySQL server"
                )

            db_info = self.conn.get_server_info()

            total_tables = None
            if self.database:
                cursor = self.conn.cursor(dictionary=True, buffered=True)
                cursor.execute(
                    "SELECT COUNT(*) AS cnt FROM information_schema.tables "
                    "WHERE table_schema = %s",
                    (self.database,),
                )
                row = cursor.fetchone()
                cursor.close()
                total_tables = int(row["cnt"]) if row else 0
                message = (
                    f"Connected to MySQL Server version {db_info} — "
                    f"{total_tables} table(s) in database '{self.database}'"
                )
            else:
                message = (
                    f"Connected to MySQL Server version {db_info} — "
                    "no database selected"
                )

            return create_response(
                success=True,
                message=message,
                data={
                    "version": db_info,
                    "database": self.database or None,
                    "total_tables": total_tables,
                },
            )
        except Error as e:
            return create_response(
                success=False, message="MySQL Connection Error", error=str(e)
            )

    def get_full_schema(self) -> Any:
        if not self.connect():
            return create_response(success=False, message="Database disconnected")

        try:
            query = """
                SELECT table_name, column_name, data_type 
                FROM information_schema.columns 
                WHERE table_schema = %s 
                ORDER BY table_name, ordinal_position;
            """

            cursor = self.conn.cursor(dictionary=True, buffered=True)
            cursor.execute(query, (self.database,))
            rows = cursor.fetchall()

            schema_map = {}
            for row in rows:
                t_name = row["TABLE_NAME"]
                if t_name not in schema_map:
                    schema_map[t_name] = {"row_count": 0, "columns": []}

                column_info = f"{row['COLUMN_NAME']}: {row['DATA_TYPE']}"
                schema_map[t_name]["columns"].append(column_info)

            for t_name in schema_map.keys():
                try:
                    cursor.execute(f"SELECT COUNT(*) as cnt FROM `{t_name}`")
                    count_res = cursor.fetchone()
                    schema_map[t_name]["row_count"] = count_res["cnt"]
                except Exception as e:
                    sentry_sdk.capture_exception(e)
                    schema_map[t_name]["row_count"] = -1

            cursor.close()

            return create_response(
                success=True,
                data={"total_tables": len(schema_map), "tables": schema_map},
            )

        except Exception as e:
            sentry_sdk.capture_exception(e)
            return create_response(
                success=False, message="MySQL Schema Extraction Failed", error=str(e)
            )

    def execute_query(self, query: str, row_limit: int | None = None) -> Any:
        if not self.connect():
            return create_response(success=False, message="Database disconnected")

        from .readonly import is_read_only_sql
        if not is_read_only_sql(query, dialect="mysql"):
            return create_response(
                success=False, message="Security: Only READ operations allowed."
            )

        try:
            cursor = self.conn.cursor(dictionary=True, buffered=True)
            cursor.execute(query)

            limit = settings.ROW_LIMIT if row_limit is None else row_limit
            if limit is not None and limit > 0:
                rows = cursor.fetchmany(limit + 1)
                truncated = len(rows) > limit
                rows = rows[:limit]
            else:
                rows = cursor.fetchall()
                truncated = False

            if truncated:
                while cursor.fetchmany(500):
                    pass

            cursor.close()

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
        except Error as e:
            return create_response(
                success=False, message="Query Execution Failed", error=str(e)
            )

    def disconnect(self):
        if self.conn and self.conn.is_connected():
            self.conn.close()
        self.is_connected = False
