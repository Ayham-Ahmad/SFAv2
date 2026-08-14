"""Token counting with the official DeepSeek V3 tokenizer.

Uses the tokenizer files the user shipped in
``deepseek_v3_tokenizer/deepseek_v3_tokenizer/`` (tokenizers-library format).
Loading is lazy and cached; if the file is unavailable (e.g. a fresh deploy
without the folder) we fall back to the old ``len(text) // 4 + 1`` heuristic so
estimation still works.
"""
import logging
from pathlib import Path

from backend.utils.paths import BASE_DIR
from api.config import settings

logger = logging.getLogger("sfa.tokenizer")

DEFAULT_TOKENIZER_DIR = BASE_DIR / "deepseek_v3_tokenizer" / "deepseek_v3_tokenizer"

_tokenizer = None


def tokenizer_path() -> Path:
    override = settings.DEEPSEEK_TOKENIZER_PATH
    if override:
        return Path(override)
    return DEFAULT_TOKENIZER_DIR / "tokenizer.json"


def _load_tokenizer():
    global _tokenizer
    if _tokenizer is not None:
        return _tokenizer
    path = tokenizer_path()
    try:
        from tokenizers import Tokenizer

        _tokenizer = Tokenizer.from_file(str(path))
        logger.info("tokenizer.loaded | path=%s", path)
    except Exception as e:
        logger.warning("tokenizer.unavailable | path=%s | err=%s", path, e)
        _tokenizer = None
    return _tokenizer


def count_tokens(text: str) -> int:
    """Estimated token count for ``text`` using the DeepSeek tokenizer.

    Falls back to the char/4 heuristic when the tokenizer file is missing or
    encoding fails, so callers never raise on token counting.
    """
    if not text:
        return 0
    tok = _load_tokenizer()
    if tok is None:
        return len(text) // 4 + 1
    try:
        return len(tok.encode(text, add_special_tokens=False).ids)
    except Exception as e:
        logger.warning("tokenizer.encode_failed | err=%s", e)
        return len(text) // 4 + 1
