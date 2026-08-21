import os
import re
from pathlib import Path

from fastapi import UploadFile, HTTPException

from api.constants import DATA_EXTENSIONS, DatabaseType, UPLOAD_DB_TYPES

SQLITE_MAGIC = b"SQLite format 3\x00"
XLSX_MAGIC = b"PK\x03\x04"
XLS_MAGIC = b"\xd0\xcf\x11\xe0"

_CHUNK_SIZE = 64 * 1024

_DISALLOWED_FILENAME_CHARS = re.compile(r"[\x00-\x1f\x7f\\/:*?\"<>|]")


def _sanitize_filename(name: str) -> str:
    """Keep the original upload name but strip anything that could be a path
    or a shell/OS hazard. The table derived from this name must match what the
    user uploaded, so we only remove unsafe characters (not spaces/dots)."""
    name = Path(name or "upload").name
    name = _DISALLOWED_FILENAME_CHARS.sub("_", name)
    name = name.strip(" .")
    return name or "upload"


async def save_data_file(
    file: UploadFile,
    db_type: str,
    target_dir: Path,
    max_bytes: int,
) -> tuple[str, int]:
    """Stream an uploaded SQLite/CSV file into `target_dir`.

    Validates the extension and content magic bytes, and stops reading as soon
    as the file exceeds `max_bytes` (the caller's remaining plan quota).

    Returns ``(absolute_path, size_bytes)``. Raises HTTPException(400) on any
    validation failure. Never trusts the client-supplied content type.
    """
    db_type = (db_type or "").lower()
    allowed_exts = DATA_EXTENSIONS.get(db_type)
    if not allowed_exts:
        raise HTTPException(
            status_code=400,
            detail="Uploads are only supported for SQLite, CSV, and Excel databases.",
        )

    ext = Path(file.filename or "").suffix.lower()
    if ext not in allowed_exts:
        human = {DatabaseType.SQLITE: ".db, .sqlite, .sqlite3", DatabaseType.CSV: ".csv", DatabaseType.EXCEL: ".xlsx, .xls, .xlsm"}
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type. Use {human.get(db_type)} for {db_type}.",
        )

    target_dir.mkdir(parents=True, exist_ok=True)

    safe_name = _sanitize_filename(file.filename or f"upload{ext}")
    stem, suffix = os.path.splitext(safe_name)
    if suffix.lower() != ext:
        suffix = ext
    dest = target_dir / f"{stem}{suffix}"
    counter = 1
    while dest.exists():
        dest = target_dir / f"{stem}_{counter}{suffix}"
        counter += 1

    total = 0
    first_chunk = True
    try:
        with open(dest, "wb") as out:
            while True:
                chunk = await file.read(_CHUNK_SIZE)
                if not chunk:
                    break

                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(
                        status_code=400,
                        detail="File is too large for your plan's storage quota.",
                    )

                if first_chunk:
                    if db_type == DatabaseType.SQLITE and not chunk.startswith(SQLITE_MAGIC):
                        raise HTTPException(
                            status_code=400,
                            detail="File is not a valid SQLite database.",
                        )
                    if db_type == DatabaseType.CSV:
                        # A UTF-16 BOM (Excel export) legitimately contains \x00
                        # bytes (every other byte of each character), so only
                        # reject NUL bytes for plain text/UTF-8 CSV files.
                        bom16 = chunk[:2] in (b"\xff\xfe", b"\xfe\xff")
                        if not bom16 and b"\x00" in chunk[:4096]:
                            raise HTTPException(
                                status_code=400,
                                detail="File is not a valid CSV/text file.",
                            )
                    if db_type == DatabaseType.EXCEL:
                        if not (chunk.startswith(XLSX_MAGIC) or chunk.startswith(XLS_MAGIC)):
                            raise HTTPException(
                                status_code=400,
                                detail="File is not a valid Excel file.",
                            )
                    first_chunk = False

                out.write(chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise

    if total == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="File is empty.")

    return str(dest), total
