import pytest
from langchain_openai import ChatOpenAI
from pydantic import ValidationError


def test_get_llm_uses_litellm_proxy(monkeypatch):
    monkeypatch.setenv("PROXY_URL", "http://litellm:4000/")
    monkeypatch.setenv("PROXY_KEY", "test-proxy-key")
    monkeypatch.setenv("LITELLM_MODEL", "groq-gpt-oss")

    from backend.api.assistant_api.core.llm import get_llm

    llm = get_llm()

    assert isinstance(llm, ChatOpenAI)
    assert llm.model_name == "groq-gpt-oss"
    assert llm.openai_api_base == "http://litellm:4000/v1"


def test_get_llm_can_bypass_litellm_cache_on_retry(monkeypatch):
    monkeypatch.setenv("PROXY_URL", "http://litellm:4000")
    monkeypatch.setenv("PROXY_KEY", "test-proxy-key")

    from backend.api.assistant_api.core.llm import get_llm

    llm = get_llm(bypass_cache=True)

    assert llm.extra_body == {"cache": {"no-cache": True}}


def test_get_llm_falls_back_to_provider_model(monkeypatch):
    monkeypatch.delenv("PROXY_URL", raising=False)
    monkeypatch.delenv("PROXY_KEY", raising=False)
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")

    from backend.api.assistant_api.core.llm import get_llm

    llm = get_llm()

    assert llm.model_name == "openai/gpt-oss-120b"


@pytest.mark.parametrize("use_proxy", [True, False])
def test_get_llm_records_callback_metrics(monkeypatch, use_proxy):
    from importlib import import_module

    from langchain_core.callbacks import CallbackManager
    from langchain_core.messages import AIMessage, HumanMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from backend.api.assistant_api.observability.metrics import Metrics

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
    monkeypatch.setenv("LLM_INPUT_COST_PER_MTOK", "2")
    monkeypatch.setenv("LLM_OUTPUT_COST_PER_MTOK", "4")
    if use_proxy:
        monkeypatch.setenv("PROXY_URL", "http://litellm:4000")
        monkeypatch.setenv("PROXY_KEY", "test-key")
        monkeypatch.setenv("LITELLM_MODEL", "groq-gpt-oss")
        model_name = "groq-gpt-oss"
    else:
        monkeypatch.delenv("PROXY_URL", raising=False)
        monkeypatch.delenv("PROXY_KEY", raising=False)
        model_name = "groq:openai/gpt-oss-120b"

    llm_module = import_module("backend.api.assistant_api.core.llm")
    test_metrics = Metrics()
    monkeypatch.setattr(llm_module, "metrics", test_metrics)
    llm = llm_module.get_llm()
    manager = CallbackManager.configure(inheritable_callbacks=llm.callbacks)
    run = manager.on_chat_model_start({}, [[HumanMessage(content="test")]])[0]
    message = AIMessage(
        content="response",
        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
    )
    run.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]))

    summary = test_metrics.summary()["llm"]
    assert summary["calls"] == 1
    assert summary["input_tokens"] == 10
    assert summary["output_tokens"] == 5
    assert summary["cost_usd"] == 0.00004
    assert test_metrics.registry.get_sample_value(
        "qa_llm_calls_total", {"model": model_name, "outcome": "success"}
    ) == 1


@pytest.mark.parametrize(
    "values",
    [
        {"proxy_url": "http://litellm:4000"},
        {"proxy_key": "test-key"},
        {"proxy_url": "http://litellm:4000", "proxy_key": " "},
        {"proxy_url": "not-a-url", "proxy_key": "test-key"},
        {"meili_url": "http://meilisearch:7700"},
        {"redis_url": "http://redis:6379"},
        {"embed_dim": 0},
    ],
)
def test_invalid_settings_are_rejected(values):
    from backend.api.assistant_api.core.config import Settings

    with pytest.raises(ValidationError):
        Settings.model_validate(values)


@pytest.mark.parametrize("missing", ["PROXY_URL", "PROXY_KEY"])
def test_incomplete_proxy_configuration_does_not_fall_back(monkeypatch, missing):
    from backend.api.assistant_api.core.llm import get_llm

    monkeypatch.setenv("PROXY_URL", "http://litellm:4000")
    monkeypatch.setenv("PROXY_KEY", "test-key")
    monkeypatch.delenv(missing)
    with pytest.raises(ValidationError, match="PROXY_URL and PROXY_KEY must both be set"):
        get_llm()


def test_settings_validate_environment_without_exposing_secrets(monkeypatch):
    from backend.api.assistant_api.core.config import Settings

    monkeypatch.setenv("PROXY_KEY", "sensitive-test-key")
    monkeypatch.setenv("EMBED_DIM", "invalid")
    with pytest.raises(ValidationError) as error:
        Settings.from_env()
    assert "sensitive-test-key" not in str(error.value)
    assert "embed_dim" in str(error.value)


def test_workflow_settings_use_repository_paths_by_default(monkeypatch):
    from pathlib import Path
    from backend.api.assistant_api.core.config import Settings

    for name in (
        "SUT_CHECKOUT_PATH", "CATALOGUE_PATH", "WORKFLOW_DATABASE_PATH",
        "SUT_REVISION", "MAINTAINERS",
    ):
        monkeypatch.delenv(name, raising=False)

    root = Path(__file__).resolve().parents[1]
    settings = Settings.from_env()
    assert settings.sut_path == root.parent
    assert settings.catalogue_path == root / "docs" / "data"
    assert settings.database_path == root / ".data" / "workflow.sqlite3"
    assert settings.sut_revision is None
    assert settings.maintainers == frozenset()
    assert (settings.sut_path / "tests").is_dir()
    assert settings.catalogue_path.is_dir()


def test_workflow_settings_use_environment_overrides(monkeypatch):
    from pathlib import Path
    from backend.api.assistant_api.core.config import Settings

    monkeypatch.setenv("SUT_CHECKOUT_PATH", "/sut")
    monkeypatch.setenv("CATALOGUE_PATH", "/catalogue")
    monkeypatch.setenv("WORKFLOW_DATABASE_PATH", "/data/workflow.sqlite3")
    monkeypatch.setenv("SUT_REVISION", "abc123")
    monkeypatch.setenv("MAINTAINERS", " alice, bob,alice, , ")
    settings = Settings.from_env()
    assert settings.sut_path == Path("/sut")
    assert settings.catalogue_path == Path("/catalogue")
    assert settings.database_path == Path("/data/workflow.sqlite3")
    assert settings.sut_revision == "abc123"
    assert settings.maintainers == frozenset({"alice", "bob"})
