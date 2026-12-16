"""Retrieval evaluation on a dev set derived from the ticket catalogue.

Every criterion of a ticket that names spec sections is one case: the query is
the criterion text and the expected sections are the ones the ticket cites.
Unknown tickets (TX-999) and tickets without references (TX-109..TX-111) have no
expected section; they are abstention cases and are reported apart.
`reference_cases.csv` is never read here; it is reserved for the final evaluation.

    python -m backend.api.assistant_api.evaluation.retrieval [--live] [--k 1 3 5] [--json]

Without --live the spec is indexed in memory ("simulated"); with --live the
already ingested Meilisearch index is queried ("live").
"""

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field

from backend.api.assistant_api.domain.models import Ticket
from backend.api.assistant_api.rag.models import ChunkKind, Retriever

DEFAULT_KS = (1, 3, 5)
UNKNOWN_TICKET_QUERY = "Support for loyalty points in the mobile application."


@dataclass(frozen=True)
class Case:
    case_id: str
    query: str
    expected_sections: tuple[str, ...]


def build_cases(tickets: list[Ticket]) -> list[Case]:
    """The query is the criterion text alone, as in the review workflow."""
    cases = [
        Case(f"{ticket.id}/{item.id}", item.text, tuple(ticket.spec_sections))
        for ticket in tickets
        for item in ticket.acceptance_criteria
    ]
    cases.append(Case("TX-999/AC-999-1", UNKNOWN_TICKET_QUERY, ()))
    return cases


def covers(section: str | None, wanted: str) -> bool:
    """A cited section also covers its subsections: "5" is met by "5.1"."""
    return section is not None and (section == wanted or section.startswith(f"{wanted}."))


def recall_at(found: list[str | None], expected: tuple[str, ...], k: int) -> float:
    hits = sum(1 for want in expected if any(covers(s, want) for s in found[:k]))
    return hits / len(expected)


def reciprocal_rank(found: list[str | None], expected: tuple[str, ...]) -> float:
    for rank, section in enumerate(found, start=1):
        if any(covers(section, want) for want in expected):
            return 1 / rank
    return 0.0


@dataclass
class Report:
    mode: str
    ks: tuple[int, ...]
    cases: int = 0
    recall: dict[int, float] = field(default_factory=dict)
    mrr: float = 0.0
    misses: list[dict] = field(default_factory=list)
    abstention: list[dict] = field(default_factory=list)
    rag_context_chars: dict[int, float] = field(default_factory=dict)
    whole_spec_chars: int = 0

    def to_dict(self) -> dict:
        data = asdict(self)
        data["recall"] = {f"recall@{k}": round(v, 3) for k, v in self.recall.items()}
        data["mrr"] = round(self.mrr, 3)
        return data


def evaluate(
    retriever: Retriever,
    cases: list[Case],
    *,
    spec_chars: int,
    mode: str,
    ks: tuple[int, ...] = DEFAULT_KS,
) -> Report:
    report = Report(mode=mode, ks=ks, whole_spec_chars=spec_chars)
    top = max(ks)
    totals = dict.fromkeys(ks, 0.0)
    context = dict.fromkeys(ks, 0)
    ranks = 0.0
    scored = 0
    for case in cases:
        passages = retriever.search(case.query, k=top, kind=ChunkKind.SPEC)
        found = [passage.chunk.section for passage in passages]
        if not case.expected_sections:
            report.abstention.append(
                {
                    "case": case.case_id,
                    "top_sections": found[:3],
                    "top_score": passages[0].score if passages else None,
                }
            )
            continue
        scored += 1
        for k in ks:
            totals[k] += recall_at(found, case.expected_sections, k)
            context[k] += sum(len(p.chunk.text) for p in passages[:k])
        ranks += reciprocal_rank(found, case.expected_sections)
        if recall_at(found, case.expected_sections, top) < 1:
            report.misses.append(
                {"case": case.case_id, "expected": list(case.expected_sections), "found": found}
            )
    report.cases = scored
    if scored:
        report.recall = {k: totals[k] / scored for k in ks}
        report.rag_context_chars = {k: context[k] / scored for k in ks}
        report.mrr = ranks / scored
    return report


def render(report: Report) -> str:
    ks = report.ks
    lines = [
        f"Retrieval evaluation ({report.mode}), {report.cases} scored criteria",
        "",
        "| Method | " + " | ".join(f"recall@{k}" for k in ks) + " | MRR | avg context chars |",
        "|---|" + "---|" * (len(ks) + 2),
        "| Lexical retrieval | "
        + " | ".join(f"{report.recall.get(k, 0):.3f}" for k in ks)
        + f" | {report.mrr:.3f} | "
        + ", ".join(f"@{k}: {report.rag_context_chars.get(k, 0):.0f}" for k in ks)
        + " |",
        "| Whole spec in prompt | "
        + " | ".join("1.000" for _ in ks)
        + f" | n/a | {report.whole_spec_chars} |",
    ]
    if report.misses:
        lines += ["", f"Criteria missing an expected section at k={max(ks)}:"]
        lines += [
            f"- {m['case']}: expected {m['expected']}, found {m['found']}" for m in report.misses
        ]
    if report.abstention:
        lines += ["", "Abstention cases (no expected section):"]
        lines += [
            f"- {a['case']}: top sections {a['top_sections']}, top score {a['top_score']}"
            for a in report.abstention
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Retrieval evaluation")
    parser.add_argument("--live", action="store_true", help="query the Meilisearch index")
    parser.add_argument("--k", type=int, nargs="+", default=list(DEFAULT_KS))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    ks = tuple(sorted(set(args.k)))

    from backend.adapters.catalog.tickets import CatalogueTicketSource
    from backend.api.assistant_api.core.config import Settings
    from backend.api.assistant_api.rag.chunking import chunk_specification
    from backend.api.assistant_api.rag.index import MemoryIndex
    from backend.api.assistant_api.rag.retriever import IndexRetriever
    from backend.api.assistant_api.workflow.factory import build_reader
    from backend.api.assistant_api.workflow.service import SPEC_SOURCE

    settings = Settings.from_env()
    reader = build_reader(settings)
    tickets = CatalogueTicketSource(settings.catalogue_path, reader).all()
    spec = reader.read_text(settings.sut_path / SPEC_SOURCE)

    if args.live:
        from backend.api.assistant_api.core.clients import create_meili_client
        from backend.api.assistant_api.rag.index import MeilisearchIndex

        if settings.meili_url is None:
            print("MEILI_URL and MEILI_KEY are required for --live.", file=sys.stderr)
            return 2
        index = MeilisearchIndex(create_meili_client(), settings.meili_index)
        mode = "live"
    else:
        index = MemoryIndex()
        index.upsert(
            chunk_specification(spec, source=SPEC_SOURCE, revision=1, content_hash="eval")
        )
        mode = "simulated"

    report = evaluate(
        IndexRetriever(index), build_cases(tickets), spec_chars=len(spec), mode=mode, ks=ks
    )
    if not report.cases:
        print("No criteria with expected sections to evaluate.", file=sys.stderr)
        return 1
    print(json.dumps(report.to_dict(), indent=2) if args.json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
