import os
import uuid
from pathlib import Path
from fastapi import UploadFile, HTTPException

ALLOWED_AVATAR_TYPES = {"image/jpeg", "image/png", "image/webp"}
ALLOWED_LOGO_TYPES = {"image/jpeg", "image/png", "image/webp", "image/svg+xml"}
MAX_FILE_SIZE = 5 * 1024 * 1024  # 5MB

UPLOADS_DIR = Path("frontend/static/images/uploads")


def _ensure_dir(subfolder: str) -> Path:
    target = UPLOADS_DIR / subfolder
    target.mkdir(parents=True, exist_ok=True)
    return target


def _validate_file(file: UploadFile, allowed_types: set[str]) -> None:
    if file.content_type not in allowed_types:
        raise HTTPException(
            status_code=400,
            detail=f"File type '{file.content_type}' not allowed. Accepted: {', '.join(allowed_types)}",
        )


async def save_upload(file: UploadFile, subfolder: str, prefix: str, allowed_types: set[str]) -> str:
    _validate_file(file, allowed_types)

    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="File too large. Maximum size is 5MB.")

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
