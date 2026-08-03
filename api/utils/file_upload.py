import os
import uuid
from pathlib import Path
from fastapi import UploadFile, HTTPException

ALLOWED_AVATAR_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_LOGO_TYPES = {"image/jpeg", "image/png", "image/webp"}
MAX_FILE_SIZE = 5 * 1024 * 1024  # 5MB

UPLOADS_DIR = Path("frontend/static/images/uploads")

# Extension -> magic bytes the file must begin with. The declared
# content_type and the sniffed magic bytes must agree, so a renamed
# executable or an SVG can never be stored.
_EXT_TO_MAGIC = {
    ".png": (b"\x89PNG\r\n\x1a\n", "image/png"),
    ".jpg": (b"\xff\xd8\xff", "image/jpeg"),
    ".jpeg": (b"\xff\xd8\xff", "image/jpeg"),
    ".webp": (b"RIFF", "image/webp"),
}


def _ensure_dir(subfolder: str) -> Path:
    target = UPLOADS_DIR / subfolder
    target.mkdir(parents=True, exist_ok=True)
    return target


def _sniff_error(content: bytes, ext: str, declared_type: str) -> str | None:
    """Return an error when the uploaded bytes don't match ext/declared type."""
    magic = _EXT_TO_MAGIC.get(ext)
    if magic is None:
        return "Unsupported image extension. Use .png, .jpg, .jpeg or .webp."
    expected_magic, expected_type = magic
    if not content.startswith(expected_magic):
        return "File contents do not match its declared type."
    if ext in (".png", ".jpg", ".jpeg", ".webp") and declared_type != expected_type:
        return "Declared file type does not match its contents."
    return None


def _validate_file(file: UploadFile, allowed_types: set[str], content: bytes) -> None:
    if file.content_type not in allowed_types:
        raise HTTPException(
            status_code=400,
            detail=f"File type '{file.content_type}' not allowed. Accepted: {', '.join(sorted(allowed_types))}",
        )

    ext = Path(file.filename or "upload.png").suffix.lower() or ".png"
    sniff_error = _sniff_error(content, ext, file.content_type)
    if sniff_error:
        raise HTTPException(status_code=400, detail=sniff_error)


async def save_upload(file: UploadFile, subfolder: str, prefix: str, allowed_types: set[str]) -> str:
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="File too large. Maximum size is 5MB.")

    _validate_file(file, allowed_types, content)

    ext = Path(file.filename or "upload.png").suffix.lower() or ".png"
    filename = f"{prefix}_{uuid.uuid4().hex[:8]}{ext}"

    upload_dir = _ensure_dir(subfolder)
    filepath = upload_dir / filename

    with open(filepath, "wb") as f:
        f.write(content)

    return f"images/uploads/{subfolder}/{filename}"


def delete_file(relative_path: str) -> None:
    if not relative_path:
        return
    full_path = Path("frontend/static") / relative_path
    if full_path.is_file():
        full_path.unlink(missing_ok=True)
