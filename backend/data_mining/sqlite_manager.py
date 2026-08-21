import sqlite3
import os
from typing import Dict, Any

import sentry_sdk

from .base import BaseDataManager
from ..utils.responses import create_response
from api.config import settings


class SQLiteManager(BaseDataManager):
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.db_path = self.config.get("PATH") or self.config.get("path")
        self.timeout = int(self.config.get("TIMEOUT", 30))
        self.conn = None

    def connect(self) -> bool:
        if self.conn:
            try:
                cursor = self.conn.cursor()
                cursor.execute("SELECT 1")
                cursor.close()
                return True
            except Exception:
                try:
                    self.conn.close()
                except Exception:
                    pass
                self.conn = None
                self.is_connected = False

        if not self.db_path or not os.path.exists(self.db_path):
            self.is_connected = False
            return False

        try:
            self.conn = sqlite3.connect(
                self.db_path, timeout=self.timeout, check_same_thread=False
            )
            self.conn.row_factory = sqlite3.Row

            cursor = self.conn.cursor()
            cursor.execute("SELECT 1")
            cursor.close()

            self.is_connected = True
            return True
        except Exception as e:
            sentry_sdk.capture_exception(e)
            self.is_connected = False
            return False

    def test_connection(self) -> Any:
        if not self.db_path or not os.path.exists(self.db_path):
            return create_response(
                success=False, message="Database file not found."
            )

        try:
            if not self.connect():
                return create_response(
                    success=False, message="Failed to connect to SQLite DB"
                )

            cursor = self.conn.cursor()
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
            tables = [row[0] for row in cursor.fetchall()]
            cursor.close()

            return create_response(
                success=True,
                message=f"Successfully connected. Found {len(tables)} tables.",
                data={"tables": tables},
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            return create_response(
                success=False, message="SQLite Connection Error", error=str(e)
            )

    def get_full_schema(self, include_samples: bool = False) -> Any:
        if not self.connect():
            return create_response(success=False, message="Database disconnected")

        try:
            cursor = self.conn.cursor()
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
            table_names = [row[0] for row in cursor.fetchall()]

            schema_map = {}
            for table in table_names:
                cursor.execute(f"PRAGMA table_info('{table}')")
                col_rows = cursor.fetchall()
                
                cursor.execute(f"SELECT COUNT(*) FROM '{table}'")
                row_count = cursor.fetchone()[0]

                if include_samples and row_count > 0:
                    cursor.execute(f"SELECT * FROM '{table}' LIMIT 1")
                    sample_data = cursor.fetchone()
                    
                    columns = []
                    for i, r in enumerate(col_rows):
                        col_name = r['name']
                        val = sample_data[i] if sample_data else "N/A"
                        columns.append(f"{col_name} (e.g., '{val}')")
                else:
                    columns = [f"{r['name']}: {r['type']}" for r in col_rows]

                schema_map[table] = {"row_count": row_count, "columns": columns}

            cursor.close()

            size_mb = os.path.getsize(self.db_path) / (1024 * 1024)
            return create_response(
                success=True,
                data={
                    "total_tables": len(table_names),
                    "tables": schema_map,
                    "total_size_mb": round(size_mb, 2),
                },
            )
        except Exception as e:
            sentry_sdk.capture_exception(e)
            return create_response(
                success=False, message="SQLite Schema Error", error=str(e)
            )

    def execute_query(self, query: str, row_limit: int | None = None) -> Any:
        if not self.connect():
            return create_response(success=False, message="Database disconnected")

        from .readonly import is_read_only_sql
        if not is_read_only_sql(query, dialect="sqlite"):
            return create_response(
                success=False, message="Security: Only READ operations allowed."
            )

        try:
            cursor = self.conn.cursor()
            cursor.execute(query)

            limit = settings.ROW_LIMIT if row_limit is None else row_limit
            if limit is not None and limit > 0:
                rows = cursor.fetchmany(limit + 1)
                truncated = len(rows) > limit
                rows = rows[:limit]
            else:
                rows = cursor.fetchall()
                truncated = False
            cursor.close()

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
            sentry_sdk.capture_exception(e)
            return create_response(
                success=False, message="Query Execution Failed", error=str(e)
            )

    def disconnect(self):
        if self.conn:
            self.conn.close()
        self.is_connected = False
