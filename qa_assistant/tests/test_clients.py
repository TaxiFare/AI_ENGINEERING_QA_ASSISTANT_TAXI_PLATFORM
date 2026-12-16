from unittest.mock import patch

import pytest

from backend.api.assistant_api.core.clients import create_meili_client, create_redis_client


def test_meili_client_uses_configured_url_and_key(monkeypatch):
    monkeypatch.setenv("MEILI_URL", "http://meilisearch:7700")
    monkeypatch.setenv("MEILI_KEY", "test-key")
    with patch("backend.api.assistant_api.core.clients.meilisearch.Client") as client:
        assert create_meili_client() is client.return_value
    client.assert_called_once_with("http://meilisearch:7700", "test-key")


def test_redis_client_uses_configured_url(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    with patch("backend.api.assistant_api.core.clients.redis.Redis.from_url") as from_url:
        assert create_redis_client() is from_url.return_value
    from_url.assert_called_once_with("redis://redis:6379/0", decode_responses=True)


def test_meili_client_requires_configuration(monkeypatch):
    monkeypatch.setenv("RAG_ENABLED", "false")
    monkeypatch.delenv("MEILI_URL", raising=False)
    monkeypatch.delenv("MEILI_KEY", raising=False)
    with pytest.raises(ValueError, match="MEILI_URL and MEILI_KEY are required"):
        create_meili_client()


def test_redis_client_requires_configuration(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    with pytest.raises(ValueError, match="REDIS_URL is required"):
        create_redis_client()
