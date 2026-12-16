from backend.adapters.catalog.tickets import CatalogueTicketSource
from backend.api.assistant_api.core.sources import SourceReader
from backend.api.assistant_api.rag.chunking import (
    chunk_specification,
    chunk_stories,
    chunk_tests,
)
from backend.api.assistant_api.rag.models import ChunkKind

from workflow_fixtures import SPEC, make_settings


def spec_chunks(text=SPEC):
    return chunk_specification(text, source="docs/SPEC.md", revision=2, content_hash="h" * 64)


def test_spec_gives_one_chunk_per_section_with_own_text():
    chunks = {chunk.section: chunk for chunk in spec_chunks()}

    # "1. Basket" only groups its subsection, so it has no chunk of its own.
    assert set(chunks) == {"1.1", "2"}
    assert "1 to 5 items" in chunks["1.1"].text
    assert "Nothing." in chunks["2"].text and "1 to 5" not in chunks["2"].text
    assert chunks["1.1"].revision == 2 and chunks["1.1"].version == "2"
    assert chunks["1.1"].line == 5


def test_heading_inside_a_code_fence_is_not_a_section():
    assert "9" not in {chunk.section for chunk in spec_chunks()}


def test_long_sections_are_split_without_losing_text():
    body = "\n\n".join(f"Paragraph {i} " + "x" * 900 for i in range(8))
    chunks = spec_chunks(f"## 1. Long\n\n{body}\n")

    assert len(chunks) > 1 and all(len(chunk.text) <= 3200 for chunk in chunks)
    assert len({chunk.key for chunk in chunks}) == len(chunks)
    assert all(f"Paragraph {i} " in "".join(c.text for c in chunks) for i in range(8))


def test_chunk_ids_are_valid_for_the_index_and_stable():
    first, second = spec_chunks(), spec_chunks()

    assert [c.id for c in first] == [c.id for c in second]
    assert all(c.id.replace("-", "").replace("_", "").isalnum() for c in first)


def stories(tmp_path):
    settings = make_settings(tmp_path)
    reader = SourceReader([settings.catalogue_path / "tabular_data",
                           settings.catalogue_path / "source_documents"])
    tickets = CatalogueTicketSource(settings.catalogue_path, reader).all()
    return chunk_stories(tickets, source="tabular_data/tickets.csv", content_hash="a" * 64)


def test_stories_give_a_ticket_chunk_and_verbatim_criterion_chunks(tmp_path):
    chunks = stories(tmp_path)
    criteria = {c.criterion_id: c for c in chunks if c.kind == ChunkKind.CRITERION}

    assert len([c for c in chunks if c.kind == ChunkKind.STORY]) == 2
    assert criteria["AC-1-2"].text == "A basket of 6 items is refused."
    # The vague wording stays vague; it must not be tidied up before indexing.
    assert criteria["AC-2-1"].text == "The shop is fast enough."
    assert criteria["AC-1-1"].module == "shop" and criteria["AC-1-1"].ticket_id == "TX-1"


def test_spec_references_are_kept_for_display_but_never_searched(tmp_path):
    from backend.api.assistant_api.rag.index import SEARCHABLE

    chunk = next(c for c in stories(tmp_path) if c.criterion_id == "AC-1-1")

    assert chunk.spec_sections == ["1.1"]
    assert "spec_sections" not in SEARCHABLE


TEST_FILE = '''
import pytest


@pytest.fixture
def client(app):
    return app


@pytest.mark.parametrize("zone", [1, 265])
def test_zone_accepted(client, zone):
    assert zone


class TestLimits:
    def test_upper(self, client):
        assert client


def make_payload():
    return {}


class Dummy:
    pass
'''


def test_test_files_are_cut_into_tests_fixtures_and_helpers():
    chunks = {c.symbol: c for c in chunk_tests(TEST_FILE, path="tests/test_a.py",
                                              content_hash="b" * 64, sha="abc123")}

    assert chunks["client"].kind == ChunkKind.FIXTURE and chunks["client"].fixtures == ["app"]
    assert chunks["test_zone_accepted"].kind == ChunkKind.TEST
    assert chunks["TestLimits.test_upper"].kind == ChunkKind.TEST
    assert chunks["make_payload"].kind == ChunkKind.HELPER
    assert chunks["Dummy"].kind == ChunkKind.HELPER
    assert chunks["test_zone_accepted"].fixtures == ["client", "zone"]
    assert all(c.sha == "abc123" for c in chunks.values())


def test_decorators_stay_in_the_chunk_so_parametrization_is_visible():
    chunk = next(c for c in chunk_tests(TEST_FILE, path="tests/test_a.py", content_hash="b" * 64)
                 if c.symbol == "test_zone_accepted")

    assert chunk.text.startswith('@pytest.mark.parametrize("zone", [1, 265])')
    assert chunk.line == 10 and chunk.end_line == 12
