import os
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationInfo, field_validator, model_validator

load_dotenv()

ASSISTANT_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    chat_model: str = "groq:openai/gpt-oss-120b"
    litellm_model: str = "groq-gpt-oss"
    proxy_url: str | None = None
    proxy_key: SecretStr | None = None
    meili_url: str | None = None
    meili_key: SecretStr | None = None
    meili_index: str = "qa_rag"
    redis_url: str | None = None
    embedding_model_name: str = "local-embeddings"
    embed_dim: int = Field(default=384, gt=0)
    tei_url: str | None = None
    sut_path: Path = ASSISTANT_ROOT.parent
    catalogue_path: Path = ASSISTANT_ROOT / "docs" / "data"
    database_path: Path = ASSISTANT_ROOT / ".data" / "workflow.sqlite3"
    sut_revision: str | None = None
    maintainers: frozenset[str] = frozenset()
    rag_enabled: bool = False
    rag_hybrid_enabled: bool = False
    llm_review_enabled: bool = False

    @field_validator("chat_model", "litellm_model", "meili_index", "embedding_model_name")
    @classmethod
    def nonempty_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty")
        return value.strip()

    @field_validator("proxy_url", "meili_url", "redis_url", "tei_url")
    @classmethod
    def valid_url(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None:
            return None
        value = value.strip()
        allowed = {"redis", "rediss"} if info.field_name == "redis_url" else {"http", "https"}
        parsed = urlsplit(value)
        if parsed.scheme not in allowed or not parsed.hostname:
            raise ValueError(f"{info.field_name} must be a valid URL")
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_credentials(self) -> Self:
        for name, url, key in (
            ("PROXY", self.proxy_url, self.proxy_key),
            ("MEILI", self.meili_url, self.meili_key),
        ):
            if (url is None) != (key is None):
                raise ValueError(f"{name}_URL and {name}_KEY must both be set")
            if key is not None and not key.get_secret_value().strip():
                raise ValueError(f"{name}_KEY must not be empty")
        if self.rag_enabled and self.meili_url is None:
            raise ValueError("RAG_ENABLED requires MEILI_URL and MEILI_KEY")
        if self.rag_hybrid_enabled and (not self.rag_enabled or self.tei_url is None):
            raise ValueError("RAG_HYBRID_ENABLED requires RAG_ENABLED and TEI_URL")
        if self.llm_review_enabled and (not self.rag_enabled or self.proxy_url is None):
            raise ValueError("LLM_REVIEW_ENABLED requires RAG_ENABLED and PROXY_URL/PROXY_KEY")
        return self

    @classmethod
    def from_env(cls) -> Self:
        chat_model = os.getenv("CHAT_MODEL", "groq:openai/gpt-oss-120b")
        return cls.model_validate(
            {
                "chat_model": chat_model,
                "litellm_model": os.getenv("LITELLM_MODEL", os.getenv("CHAT_MODEL", "groq-gpt-oss")),
                "proxy_url": os.getenv("PROXY_URL"),
                "proxy_key": os.getenv("PROXY_KEY"),
                "meili_url": os.getenv("MEILI_URL"),
                "meili_key": os.getenv("MEILI_KEY"),
                "meili_index": os.getenv("MEILI_INDEX", "qa_rag"),
                "redis_url": os.getenv("REDIS_URL"),
                "embedding_model_name": os.getenv("EMBEDDING_MODEL_NAME", "local-embeddings"),
                "embed_dim": os.getenv("EMBED_DIM", "384"),
                "tei_url": os.getenv("TEI_URL") or None,
                "sut_path": os.getenv("SUT_CHECKOUT_PATH") or ASSISTANT_ROOT.parent,
                "catalogue_path": os.getenv("CATALOGUE_PATH") or ASSISTANT_ROOT / "docs" / "data",
                "database_path": os.getenv("WORKFLOW_DATABASE_PATH") or ASSISTANT_ROOT / ".data" / "workflow.sqlite3",
                "sut_revision": os.getenv("SUT_REVISION") or None,
                "rag_enabled": os.getenv("RAG_ENABLED", "").strip().lower()
                in {"1", "true", "yes", "on"},
                "rag_hybrid_enabled": os.getenv("RAG_HYBRID_ENABLED", "").strip().lower()
                in {"1", "true", "yes", "on"},
                "llm_review_enabled": os.getenv("LLM_REVIEW_ENABLED", "").strip().lower()
                in {"1", "true", "yes", "on"},
                "maintainers": frozenset(
                    name.strip()
                    for name in os.getenv("MAINTAINERS", "").split(",")
                    if name.strip()
                ),
            }
        )
