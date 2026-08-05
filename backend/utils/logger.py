import os
import logging
import sys
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone


LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "logs")
LOG_FILE = os.path.join(LOG_DIR, "sfa.log")
MAX_BYTES = 5 * 1024 * 1024   # 5 MB per file
BACKUP_COUNT = 5               # keep last 5 rotated files


class SFAFormatter(logging.Formatter):
    COLORS = {
        logging.DEBUG: "\033[36m",
        logging.INFO: "\033[32m",
        logging.WARNING: "\033[33m",
        logging.ERROR: "\033[31m",
        logging.CRITICAL: "\033[1;31m",
    }
    RESET = "\033[0m"

    def format(self, record):
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        level = record.levelname.ljust(7)
        color = self.COLORS.get(record.levelno, "")
        msg = record.getMessage()

        line = f"[{ts}] [{level}] [{record.name}] {msg}"

        if color and hasattr(sys.stderr, "isatty") and sys.stderr.isatty():
            return f"{color}{line}{self.RESET}"
        return line


def setup_logging(level=logging.DEBUG):
    root = logging.getLogger()
    root.setLevel(level)

    for h in root.handlers[:]:
        root.removeHandler(h)

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(level)
    console.setFormatter(SFAFormatter())
    root.addHandler(console)

    os.makedirs(LOG_DIR, exist_ok=True)
    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(SFAFormatter())
    root.addHandler(file_handler)

    for name in ("urllib3", "httpx", "httpcore", "groq", "openai", "langchain", "chromadb", "sentence_transformers", "asyncio", "python_multipart"):
        logging.getLogger(name).setLevel(logging.WARNING)


setup_logging()
