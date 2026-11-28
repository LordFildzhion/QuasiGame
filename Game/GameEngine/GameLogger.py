from __future__ import annotations

import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

_logger: Optional[logging.Logger] = None
_start_monotonic: float = time.monotonic()
_configured: bool = False


def is_configured() -> bool:
    return _configured

def setup_logging(
    log_dir: str | Path,
    level: str = "DEBUG",
    enabled: bool = True,
    base_dir: str | Path | None = None,
) -> logging.Logger:
    global _logger, _start_monotonic, _configured

    logger = logging.getLogger("fishing")
    logger.handlers.clear()
    logger.propagate = False

    _start_monotonic = time.monotonic()
    _configured = True

    if not enabled:
        logger.setLevel(logging.CRITICAL + 1)
        logger.addHandler(logging.NullHandler())
        _logger = logger
        return logger

    lvl = getattr(logging, str(level).upper(), logging.DEBUG)
    logger.setLevel(lvl)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(lvl)
    console.setFormatter(formatter)
    logger.addHandler(console)

    log_path = Path(log_dir)
    if not log_path.is_absolute() and base_dir is not None:
        log_path = Path(base_dir) / log_path
    log_path.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    log_file = log_path / f"log{stamp}.txt"

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(lvl)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    _logger = logger
    logger.info("Logging started, file: %s", log_file)
    return logger


def get_logger() -> logging.Logger:
    global _logger
    if _logger is None:
        _logger = logging.getLogger("fishing")
        if not _logger.handlers:
            _logger.addHandler(logging.NullHandler())
    return _logger


def game_time() -> float:
    return time.monotonic() - _start_monotonic