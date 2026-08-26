import sentry_sdk
import asyncio
import logging
import weakref
from typing import Dict, Any, Optional, Tuple
from datetime import datetime, timezone, timedelta


logger = logging.getLogger(__name__)

from ..data_mining.sqlite_manager import SQLiteManager
from ..data_mining.csv_manager import CSVManager
from ..data_mining.mysql_manager import MySQLManager
from ..data_mining.mongo_manager import MongoManager
from ..data_mining.postgres_manager import PostgreSQLManager
from ..data_mining.path_guard import db_path_error
from api.utils.net_safety import validate_db_host
from api.utils.data_upload import UPLOAD_DB_TYPES
from api.config import settings
from api.constants import DatabaseType
from api.database.models import TentDatabase
from ..utils.encryption import decrypt_config
from ..utils.responses import create_response

DB_MANAGERS = {
    DatabaseType.SQLITE: SQLiteManager,
    DatabaseType.CSV: CSVManager,
    DatabaseType.EXCEL: SQLiteManager,
    DatabaseType.MYSQL: MySQLManager,
    DatabaseType.MONGODB: MongoManager,
    DatabaseType.POSTGRESQL: PostgreSQLManager
}


class MultiTenantDBManager:
    ### {tent_id: (manager_instance, last_used_datetime)}
    _active_managers: Dict[int, Tuple[Any, datetime]] = {}
    ### Locks are keyed by the running event loop so that a lock created inside
    ### one loop (e.g. a pytest-asyncio test) never leaks "bound to a different
    ### event loop" into the next one. The active-manager cache itself stays
    ### process-wide, so cross-session sharing is preserved.
    _loop_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
        weakref.WeakKeyDictionary()
    )
    ### per-tent serialization so concurrent queries never share a manager
    ### instance at the same time (sqlite3 / db connections are not thread-safe)
    _loop_tent_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Dict[int, asyncio.Lock]]" = (
        weakref.WeakKeyDictionary()
    )

    @classmethod
    def _get_lock(cls) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = cls._loop_locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            cls._loop_locks[loop] = lock
        return lock

    @classmethod
    def _get_tent_lock(cls, tent_id: int) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        tent_locks = cls._loop_tent_locks.get(loop)
        if tent_locks is None:
            tent_locks = {}
            cls._loop_tent_locks[loop] = tent_locks
        tent_lock = tent_locks.get(tent_id)
        if tent_lock is None:
            tent_lock = asyncio.Lock()
            tent_locks[tent_id] = tent_lock
        return tent_lock

    @staticmethod
    def get_supported_types() -> list:
        return [t.value for t in DB_MANAGERS.keys()]

    @staticmethod
    def _mongo_uri_hosts(uri: str) -> list[str]:
        hosts = []
        try:
            authority = uri.split("://", 1)[1].split("/", 1)[0].split("?", 1)[0]
        except IndexError:
            return hosts
        for entry in authority.split(","):
            entry = entry.strip()
            if "@" in entry:
                entry = entry.rsplit("@", 1)[1]
            entry = entry.split(":", 1)[0]
            if entry:
                hosts.append(entry)
        return hosts

    @staticmethod
    def _validate_config(
        db_type: str, config: Dict[str, Any], company_id: Optional[int] = None
    ) -> Optional[str]:
        config = config or {}
        db_type = (db_type or "").lower()

        if db_type in UPLOAD_DB_TYPES:
            path = config.get("PATH") or config.get("path")
            if path:
                return db_path_error(path, db_type, company_id=company_id)
            return None

        if db_type == DatabaseType.MONGODB.value:
            uri = config.get("URI") or config.get("uri")
            if uri:
                for host in MultiTenantDBManager._mongo_uri_hosts(uri):
                    error = validate_db_host(host)
                    if error:
                        return f"Invalid MongoDB URI host: {error}"
            host = config.get("HOST") or config.get("host")
            if host:
                return validate_db_host(host)
            return None

        if db_type in (DatabaseType.MYSQL.value, DatabaseType.POSTGRESQL.value):
            host = config.get("HOST") or config.get("host")
            if host:
                return validate_db_host(host)
            return None

        return None

    @staticmethod
    def _create_instance(db_type: str, config: Dict[str, Any]) -> Optional[Any]:
        # Runtime construction re-checks only the universal block (platform
        # data dir / URI schemes). The per-company upload-dir containment is
        # enforced once at write time (create/update/test) by the caller.
        config_error = MultiTenantDBManager._validate_config(db_type, config, company_id=None)
        if config_error:
            return None
        manager_class = DB_MANAGERS.get(db_type.lower())
        return manager_class(config) if manager_class else None

    @staticmethod
    def test_connection_with_config(
        db_type: str, config: Dict[str, Any], company_id: Optional[int] = None
    ) -> Dict[str, Any]:
        config_error = MultiTenantDBManager._validate_config(db_type, config, company_id=company_id)
        if config_error:
            return create_response(False, f"Invalid database configuration: {config_error}")
        manager = MultiTenantDBManager._create_instance(db_type, config)
        if not manager:
            return create_response(False, f"Unsupported DB Type: {db_type}")
        try:
            return manager.test_connection()
        finally:
            manager.disconnect()

    @staticmethod
    def _connect_timeout_for(db_type: str) -> float:
        """Connect budget for a tent, in seconds.

        File-backed databases (SQLite/CSV) import the whole file into a temp
        SQLite store inside connect() (CSV especially), so the default network
        timeout would kill a legitimate large upload mid-import. Network
        databases keep the tight budget.
        """
        if (db_type or "").lower() in UPLOAD_DB_TYPES:
            return 120.0
        return 30.0

    @staticmethod
    async def _connect_manager_guarded(manager: Any, timeout: float = 30.0) -> bool:
        """Connect in a worker thread. On timeout, the thread cannot be
        cancelled, so a cleanup task keeps waiting for it and disposes the
        connection deterministically instead of leaking it untracked."""
        task = asyncio.ensure_future(asyncio.to_thread(manager.connect))
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
        except asyncio.TimeoutError:
            asyncio.ensure_future(
                MultiTenantDBManager._settle_and_disconnect(manager, task)
            )
            return False

    @staticmethod
    async def _settle_and_disconnect(manager: Any, task: asyncio.Task) -> None:
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=15.0)
        except asyncio.TimeoutError:
            task.cancel()
        except Exception as e:
            sentry_sdk.capture_exception(e)
        try:
            await asyncio.to_thread(manager.disconnect)
        except Exception as e:
            sentry_sdk.capture_exception(e)

    @staticmethod
    async def get_manager_for_tent(tent: TentDatabase) -> Optional[Any]:
        if not tent or not tent.connection_config:
            return None

        lock = MultiTenantDBManager._get_lock()
        async with lock:
            MultiTenantDBManager._cleanup_expired_unsafe()

            cached = MultiTenantDBManager._active_managers.get(tent.db_id)
            if cached:
                cached_manager, _ = cached
                expected_class = DB_MANAGERS.get(tent.db_type.lower())
                if isinstance(cached_manager, expected_class) and cached_manager.is_connected:
                    # Trust the cached connection. Never probe it with a
                    # connect()/SELECT 1 here: this runs outside the per-tent
                    # lock and would race an in-flight execute_query() worker
                    # thread on the SAME connection, and psycopg2's libpq
                    # deadlocks on concurrent use of one connection. Staleness
                    # is handled lazily and safely: execute_query()/
                    # get_full_schema() call connect() themselves under their
                    # own serialization and reconnect if the connection died.
                    MultiTenantDBManager._active_managers[tent.db_id] = (
                        cached_manager, datetime.now(timezone.utc)
                    )
                    return cached_manager
                MultiTenantDBManager._disconnect_unsafe(tent.db_id)

            if len(MultiTenantDBManager._active_managers) >= settings.MAX_CACHED_CONNECTIONS:
                MultiTenantDBManager._evict_lru_unsafe()

            try:
                config = decrypt_config(tent.connection_config)
                manager = MultiTenantDBManager._create_instance(tent.db_type, config)
                if manager:
                    ok = await MultiTenantDBManager._connect_manager_guarded(
                        manager,
                        timeout=MultiTenantDBManager._connect_timeout_for(tent.db_type),
                    )
                    if ok:
                        MultiTenantDBManager._active_managers[tent.db_id] = (
                            manager, datetime.now(timezone.utc)
                        )
                        return manager
            except (asyncio.TimeoutError, Exception) as e:
                sentry_sdk.capture_exception(e)

        return None

    @staticmethod
    async def get_schema_for_tent(tent: TentDatabase) -> Dict[str, Any]:
        manager = await MultiTenantDBManager.get_manager_for_tent(tent)
        if not manager:
            return MultiTenantDBManager._connection_failed(tent.db_type)
        try:
            async with MultiTenantDBManager._get_tent_lock(tent.db_id):
                schema = await asyncio.wait_for(
                    asyncio.to_thread(manager.get_full_schema),
                    timeout=60.0,
                )
            if schema and schema.get("success"):
                tent.last_synced = datetime.now(timezone.utc)
            return schema
        except asyncio.TimeoutError:
            await MultiTenantDBManager.disconnect_tent(tent.db_id)
            logger.warning("tenant_manager.schema_timeout | tent=%s", tent.db_id)
            return create_response(False, "Schema retrieval timed out.")
        except Exception as e:
            await MultiTenantDBManager.disconnect_tent(tent.db_id)
            sentry_sdk.capture_exception(e)
            logger.exception("tenant_manager.schema_error | tent=%s", tent.db_id)
            return create_response(False, "Schema retrieval failed.")

    @staticmethod
    async def execute_query_for_tent(tent: TentDatabase, query: str, row_limit: int | None = None) -> Dict[str, Any]:
        if tent.db_type in UPLOAD_DB_TYPES:
            path_error = MultiTenantDBManager._check_tent_path(tent)
            if path_error:
                return create_response(False, path_error)

        manager = await MultiTenantDBManager.get_manager_for_tent(tent)
        if not manager:
            return MultiTenantDBManager._connection_failed(tent.db_type)
        tent.last_ping = datetime.now(timezone.utc)
        try:
            async with MultiTenantDBManager._get_tent_lock(tent.db_id):
                query_task = asyncio.ensure_future(
                    asyncio.to_thread(manager.execute_query, query, row_limit)
                )
                try:
                    return await asyncio.wait_for(
                        asyncio.shield(query_task),
                        timeout=60.0,
                    )
                except asyncio.TimeoutError:
                    # Give the stuck thread a bounded grace period, then cancel
                    # and release the per-tent lock so the next query is not
                    # blocked forever.
                    try:
                        await asyncio.wait_for(asyncio.shield(query_task), timeout=15.0)
                    except asyncio.TimeoutError:
                        query_task.cancel()
                    return create_response(False, "Query timed out after 60s")
        except Exception as e:
            sentry_sdk.capture_exception(e)
            logger.exception("tenant_manager.query_error | tent=%s", tent.db_id)
            return create_response(False, "Query failed")

    @staticmethod
    def _check_tent_path(tent: TentDatabase) -> Optional[str]:
        try:
            config = decrypt_config(tent.connection_config)
        except Exception:
            return "Could not decrypt database connection config."
        path = config.get("PATH") or config.get("path")
        if not path:
            return "Missing PATH in database connection config."
        return db_path_error(path, tent.db_type)

    @staticmethod
    async def probe_connection(tent: TentDatabase) -> bool:
        """Test whether a tent's database is reachable without destroying
        the cached connection.  Returns True if reachable."""
        manager = await MultiTenantDBManager.get_manager_for_tent(tent)
        if not manager:
            return False
        try:
            alive = await asyncio.wait_for(
                asyncio.to_thread(manager.connect),
                timeout=5.0,
            )
            if not alive:
                await MultiTenantDBManager.disconnect_tent(tent.db_id)
            return bool(alive)
        except asyncio.TimeoutError:
            await MultiTenantDBManager.disconnect_tent(tent.db_id)
            return False
        except Exception:
            await MultiTenantDBManager.disconnect_tent(tent.db_id)
            return False

    @staticmethod
    async def disconnect_tent(tent_id: int):
        lock = MultiTenantDBManager._get_lock()
        async with lock:
            MultiTenantDBManager._disconnect_unsafe(tent_id)

    # ── private helpers — always called while holding the lock ───────────────

    @staticmethod
    def _cleanup_expired_unsafe():
        now    = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=settings.CONNECTION_TTL_MINUTES)
        expired = [
            tid for tid, (_, lu) in MultiTenantDBManager._active_managers.items()
            if lu < cutoff
        ]
        for tid in expired:
            MultiTenantDBManager._disconnect_unsafe(tid)

    @staticmethod
    def _evict_lru_unsafe():
        if not MultiTenantDBManager._active_managers:
            return
        lru_id = min(
            MultiTenantDBManager._active_managers,
            key=lambda tid: MultiTenantDBManager._active_managers[tid][1]
        )
        MultiTenantDBManager._disconnect_unsafe(lru_id)

    @staticmethod
    def _disconnect_unsafe(tent_id: int):
        entry = MultiTenantDBManager._active_managers.pop(tent_id, None)
        if entry:
            try:
                entry[0].disconnect()
            except Exception:
                pass

    @staticmethod
    def _connection_failed(db_type: str = "") -> Dict[str, Any]:
        if (db_type or "").lower() in UPLOAD_DB_TYPES:
            return create_response(
                success=False,
                message="Could not connect to the uploaded file. It may be too large to import or is no longer present.",
            )
        return create_response(
            success=False,
            message="Could not connect to database. Check credentials or server status.",
        )