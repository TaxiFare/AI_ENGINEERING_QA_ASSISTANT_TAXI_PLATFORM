import json
import logging
import os
from datetime import datetime, timezone
from logging import LogRecord


logger = logging.getLogger("qa_assistant")


class JSONFormatter(logging.Formatter):
    def format(self, record: LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in ("operation", "error_type"):
            value = getattr(record, field, None)
            if isinstance(value, str):
                payload[field] = value
        return json.dumps(payload, ensure_ascii=False)


def configure_logging() -> None:
    level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    levels = {
        "DEBUG": logging.DEBUG,
        "INFO": logging.INFO,
        "WARNING": logging.WARNING,
        "ERROR": logging.ERROR,
        "CRITICAL": logging.CRITICAL,
    }
    if level not in levels:
        raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR, or CRITICAL")

    handler = next(
        (handler for handler in logger.handlers if isinstance(handler, _JSONHandler)),
        None,
    )
    if handler is None:
        handler = _JSONHandler()
        handler.setFormatter(JSONFormatter())
        logger.addHandler(handler)
    logger.setLevel(levels[level])
    logger.propagate = False


class _JSONHandler(logging.StreamHandler):
    pass


def log_operation_failure(operation: str, error: Exception) -> None:
    logger.error(
        "Assistant operation failed",
        extra={"operation": operation, "error_type": type(error).__name__},
    )
