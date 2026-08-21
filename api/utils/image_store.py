import hashlib
from io import BytesIO

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image, ImageOps, UnidentifiedImageError

from .file_upload import MAX_FILE_SIZE, _validate_file

AVATAR_MAX_DIM = 256
LOGO_MAX_WIDTH = 512
WEBP_QUALITY = 80


def _downscale(img: Image.Image, max_dim: int, by_width: bool = False) -> Image.Image:
    width, height = img.size
    if by_width:
        if width > max_dim:
            scale = max_dim / width
            img = img.resize((max_dim, round(height * scale)), Image.LANCZOS)
    else:
        if width > max_dim or height > max_dim:
            img.thumbnail((max_dim, max_dim), Image.LANCZOS)
    return img


def convert_image(content: bytes, max_dim: int, by_width: bool = False) -> bytes:
    try:
        img = Image.open(BytesIO(content))
        img.load()
    except (UnidentifiedImageError, OSError):
        raise HTTPException(status_code=400, detail="Invalid image file.")

    try:
        img = ImageOps.exif_transpose(img)

        if img.mode not in ("RGB", "RGBA"):
            has_alpha = img.mode in ("P", "LA") or "transparency" in img.info
            img = img.convert("RGBA" if has_alpha else "RGB")

        img = _downscale(img, max_dim, by_width)

        out = BytesIO()
        img.save(out, format="WEBP", quality=WEBP_QUALITY, method=6)
        return out.getvalue()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid image file.")


async def process_upload(file: UploadFile, allowed_types: set[str], max_dim: int, by_width: bool = False) -> bytes:
    content = await file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="File too large. Maximum size is 5MB.")

    _validate_file(file, allowed_types, content)
    return convert_image(content, max_dim, by_width)


def version_query(blob: bytes) -> str:
    return hashlib.sha1(blob).hexdigest()[:8]


def image_response(data: bytes) -> Response:
    return Response(
        content=data,
        media_type="image/webp",
        headers={
            "ETag": f'"{hashlib.sha1(data).hexdigest()}"',
            "Cache-Control": "public, max-age=31536000, immutable",
        },
    )
