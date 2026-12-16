import meilisearch
import redis

from backend.api.assistant_api.core.config import Settings


def create_meili_client() -> meilisearch.Client:
    settings = Settings.from_env()
    if settings.meili_url is None or settings.meili_key is None:
        raise ValueError("MEILI_URL and MEILI_KEY are required for Meilisearch")
    return meilisearch.Client(settings.meili_url, settings.meili_key.get_secret_value())


def create_redis_client() -> redis.Redis:
    settings = Settings.from_env()
    if settings.redis_url is None:
        raise ValueError("REDIS_URL is required for Redis")
    return redis.Redis.from_url(settings.redis_url, decode_responses=True)
