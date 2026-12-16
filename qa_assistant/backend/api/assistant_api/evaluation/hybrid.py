"""Compare existing lexical retrieval with TEI/RRF on the same live dev set."""

import argparse
import json
import time
from collections import Counter

from backend.adapters.catalog.tickets import CatalogueTicketSource
from backend.api.assistant_api.core.clients import create_meili_client
from backend.api.assistant_api.core.config import Settings
from backend.api.assistant_api.evaluation.retrieval import build_cases, evaluate
from backend.api.assistant_api.rag.chunking import chunk_specification
from backend.api.assistant_api.rag.hybrid import HybridRetriever, TEIEmbeddings
from backend.api.assistant_api.rag.index import MeilisearchIndex
from backend.api.assistant_api.rag.retriever import IndexRetriever
from backend.api.assistant_api.store.documents import content_hash
from backend.api.assistant_api.workflow.factory import build_reader
from backend.api.assistant_api.workflow.service import SPEC_SOURCE


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="include per-case results as JSON")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    if settings.meili_url is None or settings.tei_url is None:
        parser.error("MEILI_URL, MEILI_KEY and TEI_URL are required")

    reader = build_reader(settings)
    spec = reader.read_text(settings.sut_path / SPEC_SOURCE)
    digest = content_hash(spec)
    tickets = CatalogueTicketSource(settings.catalogue_path, reader).all()
    cases = build_cases(tickets)
    index = MeilisearchIndex(create_meili_client(), settings.meili_index)
    actual = index.current_spec_chunks()
    expected = chunk_specification(spec, source=SPEC_SOURCE, revision=1, content_hash=digest)

    def content_key(chunk):
        return (chunk.section, chunk.line, chunk.end_line, chunk.text)

    if (
        not actual
        or any(chunk.source != SPEC_SOURCE or chunk.content_hash != digest for chunk in actual)
        or Counter(map(content_key, actual)) != Counter(map(content_key, expected))
    ):
        raise RuntimeError("The live specification index does not match the current source; run ingestion.")

    lexical = IndexRetriever(index)
    embeddings = TEIEmbeddings(settings.tei_url, settings.embed_dim)
    info = embeddings.info()
    hybrid = HybridRetriever(lexical, index, embeddings)
    results = {}
    for name, retriever in (("lexical", lexical), ("hybrid_rrf", hybrid)):
        started = time.monotonic()
        report = evaluate(retriever, cases, spec_chars=len(spec), mode=name)
        if not report.cases:
            raise RuntimeError("No scored dev criteria were found.")
        results[name] = {
            "elapsed_seconds": round(time.monotonic() - started, 2),
            "report": report.to_dict(),
        }

    output = {
        "embedding_model": info["model_id"],
        "embedding_dimensions": settings.embed_dim,
        "document_count": len(actual),
        "note": "Hybrid uses equal-weight RRF (k=60), top-5 candidates and TEI truncation.",
        "results": results,
    }
    if args.json:
        print(json.dumps(output, indent=2))
    else:
        print(f"TEI: {info['model_id']} ({settings.embed_dim} dimensions); {len(actual)} spec chunks")
        print("| Method | recall@1 | recall@3 | recall@5 | MRR | avg context chars@3 | seconds |")
        print("|---|---|---|---|---|---|---|")
        for name, result in results.items():
            report = result["report"]
            recall = report["recall"]
            print(
                f"| {name} | {recall['recall@1']:.3f} | {recall['recall@3']:.3f} | "
                f"{recall['recall@5']:.3f} | {report['mrr']:.3f} | "
                f"{report['rag_context_chars'][3]:.0f} | {result['elapsed_seconds']:.2f} |"
            )
        print("Hybrid time includes initial document embeddings. Use --json for misses and abstention cases.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
