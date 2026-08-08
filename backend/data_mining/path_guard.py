import os

import sentry_sdk

from api.config import settings

# Directory that holds the platform's own live SQLite DB and other runtime
# data. Tent connections must never be allowed to point here.
PLATFORM_DATA_DIR = os.path.realpath("api/database/data")

# Accepted file extensions per file-backed database type.
DATA_EXTENSIONS = {
    "sqlite": (".db", ".sqlite", ".sqlite3"),
    "csv": (".csv", ".txt"),
}


def db_path_error(path: str, db_type: str, company_id: int | None = None) -> str | None:
    """Return an error message when a SQLite/CSV tent `PATH` is unsafe, else None.

    Non-file databases (mysql/postgres/mongodb) return None immediately — they
    have no filesystem path to validate.

    The platform data directory and URI schemes are always denied.

    When `company_id` is given (write time: create/update/test) the PATH must
    live inside that company's upload directory
    (``TENT_FILE_ROOT/company_{company_id}``) — that is the only place files
    are allowed to be stored, for every role including super admin.

    When `company_id` is None (runtime: query/check/schema) only the universal
    block applies, so legacy tents that predate the upload feature keep working.

    Error messages never echo server filesystem paths (C3 / M20 / H10).
    """
    if db_type not in DATA_EXTENSIONS:
        return None

    if not path or not isinstance(path, str) or not path.strip():
        return "PATH must be a non-empty string."

    if "://" in path:
        return "PATH must be a local filesystem path (URI schemes are not allowed)."

    try:
        real = os.path.realpath(path)
    except Exception as e:
        sentry_sdk.capture_exception(e)
        return "PATH could not be resolved."

    platform_dir = os.path.realpath(PLATFORM_DATA_DIR)
    if real == platform_dir or real.startswith(platform_dir + os.sep):
        return "PATH must not point inside the platform data directory."

    if company_id is None:
        return None

    root = os.path.realpath(settings.TENT_FILE_ROOT)
    upload_dir = os.path.realpath(os.path.join(root, f"company_{company_id}"))
    if real != upload_dir and not real.startswith(upload_dir + os.sep):
        return "PATH must point to a file you uploaded."
    return None
