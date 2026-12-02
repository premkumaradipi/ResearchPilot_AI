"""Logging setup for ResearchPilot AI.

Every agent run gets its own log file in the logs/ folder, for example
logs/run_20261202_180500_123.log. The log records planning steps, tool calls,
task status changes, errors, retries and final completion.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

DEFAULT_LOG_DIR = Path(__file__).resolve().parent / "logs"


def new_run_id() -> str:
    """Return a unique, sortable id for one agent run (millisecond precision)."""
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]


def setup_logger(run_id: str, log_dir: Path | str | None = None) -> logging.Logger:
    """Create a logger that writes to logs/run_<run_id>.log.

    The log file path is stored on the logger as `logger.log_path`.
    """
    directory = Path(log_dir) if log_dir else DEFAULT_LOG_DIR
    directory.mkdir(parents=True, exist_ok=True)
    log_path = directory / f"run_{run_id}.log"

    logger = logging.getLogger(f"researchpilot.{run_id}")
    logger.setLevel(logging.INFO)
    logger.propagate = False  # keep run logs out of the root logger

    if not logger.handlers:
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)-7s | %(message)s")
        )
        logger.addHandler(handler)

    logger.log_path = log_path  # type: ignore[attr-defined]
    return logger


def close_logger(logger: logging.Logger) -> None:
    """Flush and close the file handlers of a run logger."""
    for handler in list(logger.handlers):
        handler.flush()
        handler.close()
        logger.removeHandler(handler)
