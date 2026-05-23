# gem_scraper/logger.py
# ---------------------------------------------------------------------------
# Centralised logging using Loguru.
# One console sink (INFO+) and one rotating file sink (DEBUG+).
# ---------------------------------------------------------------------------

import sys
from loguru import logger
from gem_scraper.config import LOG_DIR

# Remove default loguru handler
logger.remove()

# Console sink
logger.add(
    sys.stdout,
    level="INFO",
    colorize=True,
    format=(
        "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>"
    ),
)

# File sink (rotating, DEBUG level for full trace)
logger.add(
    LOG_DIR / "gem_scraper_{time:YYYY-MM-DD}.log",
    level="DEBUG",
    rotation="10 MB",
    retention="7 days",
    compression="zip",
    enqueue=True,       # thread-safe async logging
    format=(
        "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | "
        "{name}:{function}:{line} - {message}"
    ),
)

# Re-export for use throughout the package
__all__ = ["logger"]
