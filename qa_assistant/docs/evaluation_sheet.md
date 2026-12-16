# Evaluation sheet

Every result is labelled **simulated** (in-memory BM25 index, `make eval`) or
**live** (Meilisearch index filled by `make ingest`, `make eval-live`).
Numbers not measured yet are `pending`.

## Dev set

- 31 scored criteria (TX-101..TX-108): the query is the criterion text, the expected
  sections are the `spec_sections` of its ticket in `tickets.csv`. A cited section also
  covers its subsections.
- Abstention cases, reported apart: TX-109, TX-110, TX-111 (no reference) and TX-999
  (unknown ticket).
- `reference_cases.csv` is not used. It is reserved for the final evaluation.
- Limit: references are per ticket, not per criterion, so a criterion that belongs to
  only one of two cited sections is still expected to find both. Indirect references,
  such as TX-101's section 2 via section 5.1, are absent from the expected set; the
  scores do not measure retrieval of all relevant context.

## Retrieval (spec chunks, lexical)

| Run | Mode | recall@1 | recall@3 | recall@5 | MRR | avg context chars (k=3) |
|---|---|---|---|---|---|---|
| Lexical retrieval | simulated | 0.839 | 0.952 | 0.968 | 0.938 | 2290 |
| Lexical retrieval | live | 0.839 | 0.935 | 0.984 | 0.938 | 2440 |
| Whole spec in prompt (baseline) | n/a | 1.000 | 1.000 | 1.000 | n/a | 7655 |

The k=3 character count is per criterion over raw retrieval results, not the
actual LLM payload: the workflow selects, validates, truncates and deduplicates passages
across criteria. The whole-spec row is a theoretical retrieval baseline, not
an LLM quality measurement. Supplying the entire specification makes its
recall of labelled sections 1.000 by construction; it is not a retrieval-quality
comparison. With 10 spec chunks, k=5 returns half the corpus (about 3,800 of
7,655 characters), so recall@5 says little about retrieval concision or
relevance. Recall@1 and MRR are more informative about whether relevant
sections rank near the top.

Missing at k=5: AC-101-5 (live and simulated), AC-101-4 (simulated only).

## Hybrid TEI experiment (live)

The same live Meilisearch specification index and 31 scored dev criteria were
used for both methods. Hybrid combines the lexical top five with the cosine
top five from local TEI (`BAAI/bge-small-en-v1.5`, 384 dimensions), using
equal-weight reciprocal rank fusion with k=60. Inputs are truncated to TEI's
token limit; no embeddings are written to the index and no LLM is called.

| Method | recall@1 | recall@3 | recall@5 | MRR | avg context chars@3 | total seconds |
|---|---:|---:|---:|---:|---:|---:|
| Lexical | 0.839 | 0.935 | 0.984 | 0.938 | 2440 | 0.08 |
| Hybrid RRF | 0.806 | 0.968 | 1.000 | 0.935 | 2367 | 1.79 |

These are single local runs, not a latency benchmark. Hybrid did not demonstrate
an overall ranking gain: recall@1 and MRR are slightly lower, while the
recall@3 and recall@5 increases each amount to one additional criterion in this
31-criterion dev set. Keep this as an experiment, not evidence to adopt hybrid
retrieval as the default. Hybrid time includes the
cold-start embedding of 10 spec chunks, plus the 35 scored and no-reference
queries; subsequent queries reuse the document cache. At k=5, AC-101-5 misses
one expected section lexically but not with hybrid. The ticket-level label and
indirect-reference limitations above apply to both methods, and no LLM review
quality was measured.

Dense retrieval also returned passages for the synthetic TX-999 no-reference
query, for which lexical returned none. In the actual workflow TX-999 is blocked
as an unknown ticket before retrieval. The three real no-reference tickets
returned passages with both methods; relevance and abstention were not evaluated.
Use `make eval-hybrid EVAL_HYBRID_ARGS=--json` for per-case results.

## Abstention

Raw retrieval does not refuse: TX-109..TX-111 still return passages (top scores
0.9 to 4.0 live). TX-999 returns none. The review workflow skips specification
retrieval for tickets with no named sections, so those raw matches are not sent
to the model. Relevance and abstention quality in the raw retriever remain
unmeasured.

## Exploratory LLM review: TX-101

On 2026-12-15, Qwen3-14B-MLX was called through the local model server with
tracing disabled, using the same ticket and review agent. This was an
exploratory run, not a scored benchmark or an end-to-end LiteLLM/API test.

| Context | Observation |
|---|---|
| Live retrieval and the then-active workflow filter | Sections 5.1 and 5.2 reached the model; 5.1 was truncated. The model returned indices outside the two-passage list, so validation blocked the review. |
| Full specification | All 7,655 characters were supplied as one passage. The model again returned invalid indices, so validation failed. |

The retrieved-context response identified missing section 2, which the previous filter
excluded, but also reported a contradiction about an empty body that section
5.1 explicitly says is valid. The full-spec response likewise contained
questionable findings. The two context formats also differed in passage count,
so this pilot does not establish which approach is more accurate. A comparison
needs a curated dev set, human-labelled expected findings, valid citations and
consistent passage formatting; the held-out reference set remains reserved.

The repeatable `make eval-review` command reran TX-101 with the same local
model and live retrieval. Retrieved context used 1,534 characters, 918 input
tokens and 544 output tokens (35.26 s); full spec used 7,655 characters,
2,673 input tokens and 549 output tokens (32.49 s). Both responses again failed
citation validation. These are single-run observations, not quality scores or
a reliable latency comparison. The configured default model (`groq-gpt-oss`)
has not been evaluated; the model-assisted review experiments below use Qwen.

After removing the section-name filter, a live Meilisearch context capture for
TX-101 included sections 5.1, 5.2, 2, 4 and 5.4. Section 2 reached the
assessor input; sections 4 and 5.4 may be unrelated to the ticket. This check
did not call an LLM or assess relevance.

### Qwen3.5-4B Q4_K_M in Docker

On 2026-12-16, the CPU-only llama.cpp server ran one TX-101 comparison
directly, with hybrid retrieval and tracing disabled. The Mac used an M2 Pro;
Docker had approximately 8 GiB of memory. Thinking was disabled and the
context limit was 8,192 tokens. This is exploratory, not a scored benchmark.

| Context | Characters | Input / output tokens | Time | Citation validation |
|---|---:|---:|---:|---|
| Retrieved, six passages | 4,094 | 1,738 / 320 | 32.19 s | indices in range |
| Whole spec, one passage | 7,655 | 2,676 / 2,612 | 164.37 s | invalid indices |

The retrieved response referred to section 5.1 but selected indices for
sections 2 and 5.3, so passing the index-range check did not establish that
the evidence supports the finding. The whole-spec response contained
out-of-range indices and repetitive findings. Human review is needed; these
two different context formats are not a controlled quality comparison.
The evaluation exits nonzero when citations fail validation. A separate
synthetic structured-output request through LiteLLM succeeded.

## Completed

| Item | Status |
|---|---|
| Prometheus RAG metrics | implemented: per-search counts, outcomes, latency and returned passages, before workflow selection and validation |
| Citation feedback | implemented: authenticated helpful/not helpful votes per model-selected evidence passage, persisted per user and review; no quality score calculated |
| Hybrid (TEI embeddings) | exploratory live retrieval experiment completed; optional workflow mode |

## Configured

| Item | Status |
|---|---|
| Recurring retrieval evaluation | workflow configured for pull requests, weekly and manual live retrieval runs; no quality threshold. Scheduled execution has not been verified here. |

## Pending

| Item | Status |
|---|---|
| LLM-backed review quality (with retrieval vs whole spec) | pending: exploratory runs are not a systematic, human-evaluated comparison |
| Retrieval relevance and abstention quality | pending: passages can be returned for unrelated or no-reference queries |
| Final evaluation on `reference_cases.csv` | pending |
