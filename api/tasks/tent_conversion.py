import codecs
import csv
import io
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from api.config import get_tent_root
from api.constants import DatabaseType
from api.plans import get_plan_limits
from backend.services.excel_parser import (
    build_schema_card,
    parse_excel_sheet,
)
from backend.utils.logger import logging
from backend.utils.responses import create_response

logger = logging.getLogger("sfa.tent_conversion")


def sanitize_identifier(name: str) -> str:
    """Turn a CSV base name into a SQL-safe table identifier.

    Matches the header sanitization used elsewhere (spaces/dots/dashes become
    underscores). ``my data.csv`` -> ``my_data``.
    """
    return (name or "").strip().replace(" ", "_").replace("-", "_").replace(".", "_")


def _detect_encoding(path: str) -> str:
    """Sniff a byte-order mark and return the matching Python codec (or "").

    Excel exports are commonly UTF-16 LE/BE or UTF-8-with-BOM; those files
    fail under the default ``utf-8`` reader, so the BOM — when present — wins
    over any user-supplied encoding. Returns "" when there is no BOM.

    ``utf-16`` (not ``utf-16-le``/``utf-16-be``) is returned for either UTF-16
    BOM so the codec strips the BOM from the first field name.
    """
    try:
        with open(path, "rb") as f:
            raw = f.read(4)
    except OSError:
        return ""
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return "utf-16"
    if raw.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    return ""


def _check_plan_limits(company, res_data: dict) -> tuple[bool, str | None]:
    """Plan-limit checks for a converted CSV. ``res_data`` carries the sqlite
    schema dict with ``total_tables`` and ``total_size_mb``. Returns
    (ok, error_message)."""
    limits = get_plan_limits(company.plan)
    incoming_tables = int(res_data.get("total_tables", 0))
    incoming_size_mb = float(res_data.get("total_size_mb", 0.0))

    if (int(company.total_tables_count or 0) + incoming_tables) > limits["tables"]:
        return False, (
            f"Table limit reached. This would bring your total to "
            f"{int(company.total_tables_count or 0) + incoming_tables}/{limits['tables']} tables."
        )

    if (float(company.total_storage_mb or 0.0) + incoming_size_mb) > limits["storage_mb"]:
        return False, (
            f"Storage limit reached. This database ({incoming_size_mb}MB) would exceed "
            f"your remaining quota of "
            f"{round(float(limits['storage_mb']) - float(company.total_storage_mb or 0.0), 2)}MB."
        )

    return True, None


def csv_to_sqlite(
    csv_path: str,
    db_path: str,
    *,
    delimiter: str = ",",
    encoding: str = "utf-8",
    has_header: bool = True,
) -> dict[str, Any]:
    """Import a CSV into a durable SQLite database at ``db_path`` (in-request).

    The table is named after the CSV file (sanitized), so ``my data.csv``
    becomes a table ``my_data`` inside ``my data.db`` — the fix for the old
    uuid-named tables. Returns the same sqlite schema dict shape as
    ``SQLiteManager.get_full_schema`` so callers can use it as cached_schema:
    ``{"total_tables", "tables": {name: {"row_count", "columns"}},
    "total_size_mb"}``.

    On failure the partial ``db_path`` is removed and a ``success=False``
    response is returned.
    """
    if not csv_path or not os.path.isfile(csv_path):
        return create_response(False, "CSV file not found.")

    table_name = sanitize_identifier(os.path.splitext(os.path.basename(csv_path))[0])
    if not table_name:
        table_name = "csv_table"

    # A BOM wins over the configured encoding so Excel UTF-16/UTF-8 exports
    # import correctly even when the form still says "utf-8".
    detected = _detect_encoding(csv_path)
    if detected:
        encoding = detected

    try:
        # Decode the whole file in memory so a UTF-16 file with a truncated
        # trailing byte can be repaired instead of aborting the import.
        with open(csv_path, "rb") as f:
            raw = f.read()
        if encoding == "utf-16" and len(raw) % 2 != 0:
            # Odd-length UTF-16 (after the 2-byte BOM the remaining byte count
            # must be even) is a truncated export; drop the dangling byte.
            raw = raw[:-1]
        text = raw.decode(encoding, errors="replace")

        with io.StringIO(text) as f:
            reader = csv.reader(f, delimiter=delimiter)
            try:
                headers = next(reader)
            except StopIteration:
                return create_response(False, "CSV file is empty.")

            if not has_header:
                headers = [f"column_{i}" for i in range(len(headers))]

            sanitized_headers = []
            for i, h in enumerate(headers):
                clean_name = sanitize_identifier(str(h))
                if not clean_name:
                    clean_name = "id" if i == 0 else f"column_{i}"
                sanitized_headers.append(clean_name)

            ncols = len(sanitized_headers)
            normalized_rows = []
            for row in reader:
                row = row[:ncols]
                if len(row) < ncols:
                    row = row + [None] * (ncols - len(row))
                normalized_rows.append(tuple(row))

        if os.path.exists(db_path):
            os.remove(db_path)

        # The connection must be closed explicitly: `with sqlite3.connect(...)`
        # only commits the transaction, and a dangling handle keeps the .db
        # locked on Windows so the caller cannot clean it up on failure.
        conn = sqlite3.connect(db_path)
        try:
            cols_def = ", ".join([f'"{h}" TEXT' for h in sanitized_headers])
            conn.execute(f'CREATE TABLE "{table_name}" ({cols_def})')
            if normalized_rows:
                placeholders = ", ".join(["?" for _ in sanitized_headers])
                insert_query = f'INSERT INTO "{table_name}" VALUES ({placeholders})'
                conn.executemany(insert_query, normalized_rows)
            conn.commit()
        finally:
            conn.close()

        return create_response(
            True,
            data={
                "total_tables": 1,
                "tables": {
                    table_name: {
                        "row_count": len(normalized_rows),
                        "columns": [f"{h}: TEXT" for h in sanitized_headers],
                    }
                },
                "total_size_mb": round(os.path.getsize(db_path) / (1024 * 1024), 2),
            },
        )
    except Exception as e:
        logger.error("tent_conversion.csv_to_sqlite error: %s", e)
        try:
            if os.path.exists(db_path):
                os.remove(db_path)
        except OSError:
            pass
        return create_response(False, f"CSV import failed: {e}")


def excel_to_sqlite(
    excel_path: str,
    db_path: str,
    *,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Import an Excel workbook into a durable SQLite database at ``db_path``.

    Uses header-row detection, metadata extraction, category-row handling,
    and type coercion instead of the naive 'row 0 = headers' approach.
    Each visible sheet becomes a separate table with real column names
    and proper types.

    Returns the same sqlite schema dict shape as ``csv_to_sqlite`` so callers
    can use it as cached_schema: ``{"total_tables", "tables": {name:
    {"row_count", "columns", "schema_card"}}, "total_size_mb"}``.

    On failure the partial ``db_path`` is removed and a ``success=False``
    response is returned.
    """
    if not excel_path or not os.path.isfile(excel_path):
        return create_response(False, "Excel file not found.")

    try:
        xls = pd.ExcelFile(excel_path)
        sheet_names = xls.sheet_names
        if sheet_name:
            sheet_names = [s for s in sheet_names if s == sheet_name]
        if not sheet_names:
            return create_response(False, "Excel file contains no data sheets.")

        if os.path.exists(db_path):
            os.remove(db_path)

        conn = sqlite3.connect(db_path)
        total_rows = 0
        tables_info: dict[str, dict[str, Any]] = {}

        try:
            existing_names: set[str] = set()
            for raw_sheet in sheet_names:
                parsed = parse_excel_sheet(excel_path, raw_sheet)
                if parsed.dataframe.empty:
                    continue

                df = parsed.dataframe

                table_name = sanitize_identifier(raw_sheet)
                if not table_name:
                    table_name = "sheet"
                safe_table = table_name
                counter = 1
                while safe_table in existing_names:
                    safe_table = f"{table_name}_{counter}"
                    counter += 1
                existing_names.add(safe_table)

                df.to_sql(safe_table, conn, if_exists="replace", index=False)

                schema_card = build_schema_card(safe_table, df, parsed.metadata)

                row_count = len(df)
                total_rows += row_count

                col_type_map = {}
                for col_info in schema_card["columns"]:
                    col_type_map[col_info["name"]] = col_info["dtype"]
                column_strings = []
                for c in df.columns:
                    dtype_str = col_type_map.get(c, "object")
                    column_strings.append(f"{c}: {dtype_str}")

                tables_info[safe_table] = {
                    "row_count": row_count,
                    "columns": column_strings,
                    "schema_card": schema_card,
                }
            conn.commit()
        finally:
            conn.close()

        total_tables = len(tables_info)
        return create_response(
            True,
            data={
                "total_tables": total_tables,
                "tables": tables_info,
                "total_size_mb": round(os.path.getsize(db_path) / (1024 * 1024), 2),
            },
        )
    except Exception as e:
        logger.error("tent_conversion.excel_to_sqlite error: %s", e)
        try:
            if os.path.exists(db_path):
                os.remove(db_path)
        except OSError:
            pass
        return create_response(False, f"Excel import failed: {e}")


def _delete_upload_if_rooted(path: str) -> None:
    """Best-effort delete of a source file, only when inside TENT_FILE_ROOT."""
    try:
        root = get_tent_root()
        real = os.path.realpath(path)
        if real.startswith(root + os.sep) and os.path.isfile(real):
            os.remove(real)
    except OSError:
        pass


def convert_csv_in_background(db_id: int, db_factory=None) -> None:
    """Finish a pending 'converting' CSV tent after the HTTP request returns.

    Runs in a background thread with its own DB session so the request that
    created the tent can respond immediately (this was the "stuck modal"
    bug — the conversion used to happen inside the request).

    On success the tent becomes 'ready', the company's tables/storage counters
    are charged, and the source CSV is deleted. On failure the tent is marked
    'error' and the CSV is kept so the user can retry via the replace-file
    flow without re-uploading.

    ``db_factory`` is injectable for tests; the default is the app SessionLocal.
    A session created by the worker itself is always closed; an injected
    session is left open because the caller owns it.
    """

    def _convert(config, db_path):
        return csv_to_sqlite(
            config.get("PATH") or "",
            db_path,
            delimiter=str(config.get("DELIMITER") or ","),
            encoding=str(config.get("ENCODING") or "utf-8"),
            has_header=bool(config.get("HEADER", True)),
        )

    _convert_in_background(db_id, "CSV", "csv_import", _convert, db_factory)


def convert_excel_in_background(db_id: int, db_factory=None) -> None:
    """Finish a pending 'converting' Excel tent after the HTTP request returns.

    Mirrors ``convert_csv_in_background`` but for Excel uploads. Each sheet
    becomes a table in the resulting SQLite database.

    ``db_factory`` is injectable for tests; the default is the app SessionLocal.
    """

    def _convert(config, db_path):
        return excel_to_sqlite(config.get("PATH") or "", db_path)

    _convert_in_background(db_id, "Excel", "excel_import", _convert, db_factory)


def _convert_in_background(
    db_id: int,
    label: str,
    source: str,
    convert_fn,
    db_factory=None,
) -> None:
    """Shared implementation for CSV/Excel background conversion.

    ``label`` is used in user-facing messages (e.g. "CSV", "Excel").
    ``source`` is the notification source key (e.g. "csv_import").
    ``convert_fn(config, db_path) -> dict`` runs the format-specific conversion.
    ``db_factory`` is injectable for tests; the default is the app SessionLocal.
    A session created by the worker itself is always closed; an injected
    session is left open because the caller owns it.
    """
    import sentry_sdk

    from api.constants import (
        ActionType,
        NotificationLevel,
        NotificationScope,
        TableName,
        TentStatus,
    )
    from api.database.database import SessionLocal
    from api.database.events import CompanyCRUD, SystemNotificationCRUD
    from api.database.events.modify_events import ModificationCRUD
    from api.database.models import TentDatabase
    from api.utils.modify_helpers import get_current_snapshot
    from backend.utils.encryption import decrypt_config, encrypt_config

    own_session = db_factory is None
    session = (db_factory or SessionLocal)()
    db_path = ""
    try:
        tent = session.get(TentDatabase, db_id)
        if tent is None:
            return

        config = {}
        try:
            config = decrypt_config(tent.connection_config) or {}
        except Exception:
            pass

        src_path = config.get("PATH") or ""
        db_path = config.get("TARGET_PATH") or ""
        actor_id = config.get("ACTOR_ID")
        if not src_path or not os.path.isfile(src_path) or not db_path:
            tent.db_status = TentStatus.ERROR
            session.commit()
            return

        result = convert_fn(config, db_path)
        if not result.get("success"):
            tent.db_status = TentStatus.ERROR
            session.commit()
            SystemNotificationCRUD.create(
                session,
                message=f"{label} '{tent.db_name}' failed to import: {result.get('message')}",
                level=NotificationLevel.ERROR,
                source=source,
                details=result.get("message") or "Import failed.",
                entity_id=tent.db_id,
                scope=NotificationScope.USER if actor_id else NotificationScope.ALL,
                recipient_id=actor_id if actor_id else None,
            )
            return

        res_data = result.get("data", {})
        company = None
        if tent.company_id:
            company = CompanyCRUD.get_by_id(session, tent.company_id)

        if company:
            ok, err = _check_plan_limits(company, res_data)
            if not ok:
                try:
                    if os.path.exists(db_path):
                        os.remove(db_path)
                except OSError:
                    pass
                tent.db_status = TentStatus.ERROR
                session.commit()
                SystemNotificationCRUD.create(
                    session,
                    message=f"{label} '{tent.db_name}' could not be added: {err}",
                    level=NotificationLevel.ERROR,
                    source=source,
                    details=err,
                    entity_id=tent.db_id,
                    scope=NotificationScope.USER if actor_id else NotificationScope.ALL,
                    recipient_id=actor_id if actor_id else None,
                )
                return

        tent.db_type = DatabaseType.SQLITE.value
        tent.connection_config = encrypt_config({"PATH": db_path, "TIMEOUT": 30})
        tent.cached_schema = res_data
        tent.is_connected = True
        tent.is_active = True
        tent.db_status = TentStatus.READY
        tent.last_synced = datetime.now(timezone.utc)

        if company:
            old_snapshot = get_current_snapshot(company)
            company.total_tables_count = int(company.total_tables_count or 0) + int(
                res_data.get("total_tables", 0)
            )
            company.total_storage_mb = round(
                float(company.total_storage_mb or 0.0)
                + float(res_data.get("total_size_mb", 0.0)),
                2,
            )
            ModificationCRUD.record_modification(
                session,
                TableName.COMPANIES,
                company.company_id,
                ActionType.UPDATE,
                actor_id,
                old_snapshot,
            )

        session.commit()

        _delete_upload_if_rooted(src_path)
    except Exception as e:
        logger.error("tent_conversion._convert_in_background error: %s", e)
        sentry_sdk.capture_exception(e)
        try:
            session.rollback()
        except Exception:
            pass
        try:
            if db_path and os.path.exists(db_path):
                os.remove(db_path)
        except OSError:
            pass
        try:
            failed = session.get(TentDatabase, db_id)
            if failed is not None:
                failed.db_status = TentStatus.ERROR
                session.commit()
        except Exception:
            try:
                session.rollback()
            except Exception:
                pass
    finally:
        if own_session:
            session.close()
