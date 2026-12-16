import os
import uuid

import pytest

from backend.api.assistant_api.rag.index import MemoryIndex, MeilisearchIndex
from backend.api.assistant_api.rag.models import Chunk, ChunkKind

MEILI_URL = os.getenv("MEILI_TEST_URL")
MEILI_KEY = os.getenv("MEILI_TEST_KEY")


@pytest.fixture(params=["memory", "meilisearch", "meilisearch_with_embedder"])
def index(request):
    if request.param == "memory":
        yield MemoryIndex()
        return
    if not (MEILI_URL and MEILI_KEY):
        pytest.skip("Set MEILI_TEST_URL and MEILI_TEST_KEY to test against Meilisearch.")
    import meilisearch

    client = meilisearch.Client(MEILI_URL, MEILI_KEY)
    uid = f"test_{uuid.uuid4().hex[:12]}"
    instance = MeilisearchIndex(client, uid)
    if request.param == "meilisearch_with_embedder":
        # The deployed index is created with a user-provided embedder (scripts/meili-init.sh).
        task = client.create_index(uid, {"primaryKey": "id"})
        client.wait_for_task(task.task_uid)
        task = client.index(uid).update_embedders(
            {"local-embeddings": {"source": "userProvided", "dimensions": 384}}
        )
        client.wait_for_task(task.task_uid)
    instance.prepare()
    yield instance
    client.delete_index(uid)


def chunk(key, text, *, source="docs/SPEC.md", version="1", kind=ChunkKind.SPEC, **extra):
    return Chunk(key=key, kind=kind, source=source, version=version,
                 content_hash="h" * 64, text=text, **extra)


def keys(passages):
    return [p.chunk.key for p in passages]


def test_search_finds_the_matching_chunk(index):
    index.upsert([
        chunk("a", "Zones from 1 to 265 are accepted", heading="Zones"),
        chunk("b", "The health endpoint reports readiness", heading="Health"),
    ])

    assert keys(index.search("which zones are accepted", k=3))[0] == "a"


def test_current_spec_chunks_exclude_other_kinds_and_retired_or_deleted(index):
    index.upsert([
        chunk("spec-current", "current", source="spec.md", version="2"),
        chunk("spec-old", "old", source="spec.md", version="1"),
        chunk("spec-deleted", "deleted", source="deleted.md"),
        chunk("test", "test", source="test.py", kind=ChunkKind.TEST),
    ])
    index.retire("spec.md", "2")
    index.mark_deleted("deleted.md")
    assert [item.key for item in index.current_spec_chunks()] == ["spec-current"]


def test_upsert_twice_does_not_duplicate(index):
    items = [chunk("a", "alpha"), chunk("b", "beta")]
    index.upsert(items)
    index.upsert(items)

    assert index.count() == 2


def test_old_versions_are_kept_but_not_returned(index):
    index.upsert([chunk("v1", "old wording about zones", version="1")])
    index.upsert([chunk("v2", "new wording about zones", version="2")])

    assert index.retire("docs/SPEC.md", "2") == 1
    assert keys(index.search("zones", k=5)) == ["v2"]
    assert index.count() == 2
    assert index.retire("docs/SPEC.md", "2") == 0


def test_deleted_sources_are_not_returned_and_not_listed(index):
    index.upsert([chunk("a", "alpha zones", source="docs/A.md"),
                  chunk("b", "beta zones", source="docs/B.md")])

    assert index.mark_deleted("docs/A.md") == 1
    assert keys(index.search("zones", k=5)) == ["b"]
    assert index.sources([ChunkKind.SPEC]) == {"docs/B.md"}


def test_kind_and_field_filters(index):
    index.upsert([
        chunk("s", "limit of zones", kind=ChunkKind.SPEC),
        chunk("t", "limit of zones", kind=ChunkKind.TEST, source="tests/t.py", symbol="test_zones"),
        chunk("c", "limit of zones", kind=ChunkKind.CRITERION, source="stories.md",
              ticket_id="TX-1", criterion_id="AC-1-1"),
    ])

    assert keys(index.search("limit zones", k=5, kinds=[ChunkKind.TEST])) == ["t"]
    assert keys(index.search("limit zones", k=5, filters={"ticket_id": "TX-1"})) == ["c"]
    assert set(keys(index.search("limit zones", k=5))) == {"s", "t", "c"}


def test_unknown_filters_are_refused(index):
    with pytest.raises(ValueError):
        index.search("zones", k=1, filters={"text": "x"})


def test_references_named_by_a_story_do_not_influence_ranking(index):
    index.upsert([
        chunk("c", "unrelated wording", kind=ChunkKind.CRITERION, source="stories.md",
              spec_sections=["5.1"]),
    ])

    assert index.search("5.1", k=5) == []


def test_empty_query_returns_nothing(index):
    index.upsert([chunk("a", "alpha")])

    assert index.search("   ", k=5) == []


def test_documents_opt_out_of_user_provided_embedders():
    """Meilisearch rejects documents without vectors for a userProvided embedder."""
    from types import SimpleNamespace

    written = []

    class FakeIndex:
        def get_embedders(self):
            return SimpleNamespace(embedders={
                "local-embeddings": SimpleNamespace(source="userProvided"),
                "auto": SimpleNamespace(source="rest"),
            })

        def add_documents(self, documents):
            written.extend(documents)
            return SimpleNamespace(task_uid=1)

        def update_settings(self, body):
            return SimpleNamespace(task_uid=0)

    class FakeClient:
        def index(self, uid):
            return FakeIndex()

        def get_index(self, uid):
            return FakeIndex()

        def wait_for_task(self, uid, timeout_in_ms=0):
            return SimpleNamespace(status="succeeded")

    index = MeilisearchIndex(FakeClient(), "x")
    index.prepare()
    index.upsert([chunk("a", "alpha")])

    assert written[0]["_vectors"] == {"local-embeddings": None}


def test_a_word_missing_from_the_index_does_not_hide_the_results(index):
    index.upsert([
        chunk("t", "def test_invalid_zone_is_rejected_with_422(): assert status == 422",
              kind=ChunkKind.TEST, source="tests/t.py", symbol="test_invalid_zone"),
        chunk("s", "The health endpoint reports readiness", kind=ChunkKind.SPEC),
    ])

    # "faulty" and "sorted" occur nowhere, but 422 and zone do.
    found = index.search("returns 422 and names the faulty zone fields, sorted", k=3)
    assert keys(found) == ["t"]


def test_words_match_exactly_and_rare_words_weigh_more(index):
    index.upsert([
        chunk("a", "zones accepted everywhere"),
        chunk("b", "zone 9999 is refused"),
        chunk("c", "accepted values and accepted ranges and accepted types"),
    ])

    assert index.search("zonesx", k=3) == []  # no near-miss matching
    assert keys(index.search("zone refused", k=3))[0] == "b"
