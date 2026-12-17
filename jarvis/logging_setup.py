from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

from .config import LOG_DIR, ensure_dirs


def setup_logging(level: str = "INFO", max_bytes: int = 10 * 1024 * 1024, backup_count: int = 3) -> logging.Logger:
    ensure_dirs()
    logger = logging.getLogger("jarvis")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False
    if logger.handlers:
        return logger

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    logger.addHandler(console)

    file_handler = logging.handlers.RotatingFileHandler(
        Path(LOG_DIR) / "jarvis.log",
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    for noisy in ("httpx", "httpcore", "urllib3", "faster_whisper", "onnxruntime", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"jarvis.{name}")
