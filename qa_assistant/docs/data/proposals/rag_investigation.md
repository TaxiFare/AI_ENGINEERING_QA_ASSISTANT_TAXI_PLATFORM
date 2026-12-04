# Capstone Project: RAG-Based Unit Test Generation for Pull Requests

For this use case, the strongest starting point is **not pure lexical or pure vector RAG**, but rather **AST/function-level chunking + hybrid retrieval (BM25 + embeddings) + PR-diff-focused context selection**. For code, semantic similarity alone is not enough; exact matches on function names, imports, and test names are also critical.

## Recommended architecture

```text
GitHub PR webhook
      │
      ▼
PR orchestrator (queue + idempotency)
      │
      ├─ PR diff / changed files
      ├─ Repo snapshot at PR head
      ├─ Symbol & dependency graph
      ▼
Retriever: BM25 + vector search + RRF
      │
      ▼
Context builder: changed code + callers/callees + existing tests
      │
      ▼
LLM API: generate_test
      │
      ▼
Validation: run tests, lint, deduplication check
      │
      ▼
PR comment / commit / review request
```

GitHub’s `pull_request` webhook captures PR activity; you should retrieve the files changed by the PR and its head commit separately through the GitHub API. Instead of connecting the webhook directly to the LLM call, write events to a queue and process them asynchronously—this is better for retries and race-condition management.

## Lexical or semantic?

| Layer                | Recommendation                            | Why                                                                                                                                                                            |
| -------------------- | ----------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Lexical / sparse** | BM25 or similar                           | Provides exact matching on identifiers such as `calculate_discount`, `test_calculate_discount`, and import paths. BM25 has been shown to be strong for code-to-code retrieval. |
| **Dense / vector**   | Code-aware embeddings                     | Useful for natural-language or conceptual queries such as “Which business logic does this function test?”                                                                      |
| **Fusion**           | Combine BM25 and vector results using RRF | Provides both identifier-level precision and semantic similarity; reduces dependence on a single retrieval method.                                                             |
| **Structural**       | AST + call graph                          | Necessary for identifying the functions actually affected by a PR, their callers/callees, and existing tests.                                                                  |

**Short answer:** Do not remove lexical retrieval, but do not use it alone either; build **hybrid retrieval**. Instead of relying on a single “semantic” approach, BM25 + embeddings + AST/call-graph-based context expansion is more suitable.

## Chunking: use AST

Instead of splitting code by line count, split it at **function, method, class, and module boundaries using Tree-sitter / AST**. AST-based chunking preserves semantic structure better than fixed line-based splitting.

Practical chunk units:

- **Primary chunk:** A single function or method, including its signature, docstring, body, and decorators.
- **Secondary chunk:** A class-level summary, including class name, important method signatures, state, and dependencies.
- **Module chunk:** Imports, public API, important constants, and the module docstring.
- **Test chunk:** A test function plus related fixtures/helpers; store which production function the test exercises as metadata.

Aim for **64–128 lines / approximately 1–2K tokens** per chunk initially; reduce it to 32–64 lines if your LLM has a small context window.

Importantly, do not index a chunk as code alone; index it with **structured metadata**:

```json
{
  "repo": "org/repo",
  "path": "src/payments/discount.py",
  "symbol": "DiscountService.calculate_discount",
  "symbol_type": "method",
  "language": "python",
  "start_line": 42,
  "end_line": 78,
  "imports": ["Money", "DiscountRule"],
  "calls": ["DiscountRule.apply", "Money.multiply"],
  "called_by": ["CheckoutService.total"],
  "tests": ["tests/test_discount.py::test_percentage_discount"],
  "content": "<function source>"
}
```

## Embedding selection

- **Embedding model:** For an initial version, `text-embedding-3-small` is sufficient and practical.
- **Embedding input:** Do not embed only the function body; embed enriched text such as `file path + class + function signature + docstring + imports + body`.
- **Query:** Search using changed symbols extracted from the PR diff, the PR title/description, and queries such as “existing tests that exercise this behavior.”
- **Vector database:** For a small or medium-sized repository, pgvector, Qdrant, or Chroma is sufficient. PostgreSQL + pgvector may have the lowest operational overhead initially.

Use embeddings for the “meaning of a code fragment”; however, **they are not sufficient on their own for duplicate-test detection**. Two tests may have high embedding similarity but still contain different assertions or catch different failure classes.

## How to build PR-time context

Sending only the PR ID to the API is not enough; the orchestrator should prepare the following context:

1. **Parse the PR diff:** Identify affected functions, classes, and files from added/changed lines.
2. **Direct context:** Full source code, imports, and signatures of changed functions.
3. **Dependency context:** Callers and callees via the call graph; interface/protocol definitions.
4. **Test context:** Existing tests for the same module, test fixtures, mocks, and test helpers.
5. **Similar tests:** Retrieve the 5–15 most similar existing tests using hybrid retrieval; these indicate what is already covered.
6. **Repository conventions:** Test framework, directory structure, naming conventions, fixture usage, and lint rules.

This prevents the LLM from writing generic tests based only on the diff; it lets the model understand the change’s actual contract within the repository and the existing test style.

## Preventing duplicate tests

Split duplicate detection into two stages:

### Before generation

Give the LLM these instructions:

- “First inspect the existing tests; if a test already validates the same input/output behavior, do not write a new one.”
- “For each new test, explicitly state the behavior covered, input class, and assertion.”
- “Generate tests only for behaviors changed by the PR diff.”
- “Target a distinct edge case, failure path, boundary condition, or regression scenario that existing tests do not cover.”

In retrieval, give existing tests **high weight**; especially include tests associated with the same production function as mandatory context.

### After generation

Immediately run the generated test and apply these checks:

- Is the test deterministic, or is it flaky?
- Does the new test pass in isolation?
- Do existing tests break?
- Does the test actually cover a new behavior?
- Is it similar to existing tests in terms of AST/token similarity and coverage overlap?

Coverage overlap only identifies a **candidate duplicate**; it is not proof of equivalence. Per-test coverage and, when needed, limited mutation testing provide stronger signals for determining whether a test catches failures that another test already catches.

## Index update strategy

Do not re-index the entire repository on every PR. Instead:

- Check out the repository at the PR head commit.
- Re-parse changed files with AST.
- Delete and re-embed affected function/class/module chunks.
- Update the call graph and `called_by` / `tests` relationships.
- Synchronize the index with the head commit when the PR is merged or the branch is updated.
- Add `commit_sha`, `updated_at`, and `source_version` to every index record to reduce stale-context risk.

If you want to test the PR’s **pre-merge state**, do not pollute the production index; use a temporary or branch-scoped index layer for the PR head. This prevents different PRs from corrupting one another’s context.

## Recommended initial stack

| Component     | Recommendation                                                        |
| ------------- | --------------------------------------------------------------------- |
| Trigger       | GitHub webhook: `pull_request.opened` and `synchronize`               |
| Orchestrator  | A small worker + queue; e.g., Celery/RQ                               |
| Parsing       | Tree-sitter; language-specific Python/TS/Java AST                     |
| Chunking      | Function/method-first AST chunking; 64–128-line upper limit           |
| Lexical index | PostgreSQL full-text search or OpenSearch/BM25                        |
| Vector index  | pgvector, Qdrant, or Chroma                                           |
| Embedding     | `text-embedding-3-small`; move to a stronger code embedding if needed |
| Fusion        | BM25 + vector + Reciprocal Rank Fusion (RRF)                          |
| Graph         | Simple call/import graph; Neo4j is not required for the first version |
| LLM           | Your existing `generate_test` endpoint                                |
| Validation    | Test execution, linting, coverage overlap, AST similarity             |
| Feedback      | PR comment, failed-test report, human approval                        |

## Recommendation for the first version

For the MVP, build the following:

1. Create a **function/method-level index** using AST.
2. Maintain both **BM25 and embedding** indexes for every chunk.
3. Extract changed symbols from the PR diff; add their callers/callees and existing tests.
4. Retrieve 10–20 chunks and 5–10 existing tests using hybrid retrieval.
5. Ask the LLM specifically: **“Which behavior is not yet covered?”**
6. Run the generated test in a sandbox; if it fails or shows high similarity to existing tests, do not automatically commit it to the PR—first propose it as a review comment.

This setup meets your “RAG-based test generation” goal; however, the biggest quality gains usually come not from the embedding model, but from **correct chunking, PR-diff-focused context assembly, and post-generation validation**.
