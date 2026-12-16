import json
import logging

import pytest

from backend.api.assistant_api.core.logging import JSONFormatter, configure_logging, logger


def test_json_formatter_includes_only_approved_metadata():
    record = logging.LogRecord(
        "qa_assistant", logging.ERROR, __file__, 10, "Operation failed", (), None
    )
    record.operation = "analyze"
    record.error_type = "RuntimeError"
    record.token = "secret-token"
    record.unserializable = object()

    result = json.loads(JSONFormatter().format(record))
    assert result["timestamp"].endswith("Z")
    assert result["level"] == "ERROR"
    assert result["operation"] == "analyze"
    assert result["error_type"] == "RuntimeError"
    assert "secret-token" not in json.dumps(result)
    assert "unserializable" not in result


def test_configure_logging_is_idempotent_and_validates_level(monkeypatch, capsys):
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "level", logger.level)
    monkeypatch.setattr(logger, "propagate", logger.propagate)
    monkeypatch.setenv("LOG_LEVEL", "ERROR")
    configure_logging()
    configure_logging()
    assert len(logger.handlers) == 1
    logger.info("Not shown")
    logger.error("One error")
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["message"] == "One error"

    monkeypatch.setenv("LOG_LEVEL", "invalid")
    with pytest.raises(ValueError, match="LOG_LEVEL"):
        configure_logging()


def test_app_startup_applies_log_level(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setattr(logger, "handlers", [])
    monkeypatch.setattr(logger, "level", logger.level)
    monkeypatch.setattr(logger, "propagate", logger.propagate)
    from backend.api.assistant_api.main import app

    with TestClient(app):
        assert logger.level == logging.DEBUG
        assert len(logger.handlers) == 1
