# Python Test Assistant

The assistant analyzes Python code, generates pytest tests, explains tests, and
provides a conversational chat. It consists of a Streamlit UI, a FastAPI
authentication service, and a FastAPI assistant service backed by LangGraph
agents. Each authenticated user has separate conversation histories.

The complete pipeline analyzes application code first. If it is assessed as
optimal, the pipeline generates and explains tests; otherwise, it returns the
analysis only. Model responses may vary and generated code should be reviewed
before use.

## Project structure

The active application is organized as follows (individual route, agent, UI,
and test files and `.gitkeep` placeholders are omitted):

```text
qa_assistant/
├── backend/
│   ├── adapters/
│   │   ├── catalog/             # Simulated ticket source
│   │   ├── github/              # Reserved
│   │   ├── jira/                # Reserved
│   │   └── slack/               # Reserved
│   └── api/
│   │   ├── assistant_api/
│   │   │   ├── agents/          # Analysis, chat, and test agents
│   │   │   ├── core/            # Configuration, clients, LLM, schemas, sources
│   │   │   ├── domain/          # Tickets, reviews, and reports
│   │   │   ├── memory/          # Conversation and pipeline history
│   │   │   ├── observability/   # HTTP and LLM metrics
│   │   │   ├── prompts/
│   │   │   ├── routes/
│   │   │   ├── services/        # Reserved
│   │   │   ├── store/           # SQLite reviews and versioned documents
│   │   │   ├── utils/           # Reserved
│   │   │   ├── workflow/        # Ticket review processing
│   │   │   ├── Dockerfile.assistant
│   │   │   ├── main.py
│   │   │   └── requirements.txt
│   │   └── authentication_api/
│   │       ├── core/
│   │       ├── routes/
│   │       ├── Dockerfile.auth
│   │       ├── main.py
│   │       └── requirements.txt
├── docs/data/                   # Catalogue, source documents, evaluation data
├── frontend/
│   ├── streamlit_ui/
│   ├── app.py
│   ├── Dockerfile.streamlit
│   └── requirements.txt
├── litellm/config.yaml
├── monitoring/prometheus.yml
├── scripts/meili-init.sh
├── tests/                       # Assistant tests
├── docker-compose.yml
├── Dockerfile.test
├── Makefile
├── pyproject.toml
├── qa_assistant.code-workspace
├── README.QA_ASSISTANT.md
└── uv.lock
```

## VS Code workspace

Open [qa_assistant.code-workspace](./qa_assistant.code-workspace) in VS Code
using **File > Open Workspace from File**, or run this from the repository root
if the `code` command is available:

```bash
code qa_assistant/qa_assistant.code-workspace
```

The workspace opens `qa_assistant/` as its root, rather than the entire
repository. When using it:

- A new integrated terminal normally starts in `qa_assistant/`; verify with
  `pwd` and return to that directory if you have changed it. Terminal settings
  can override the starting directory.
- Run this README's commands from that directory. For example, `make tests`
  uses the assistant's Makefile and `uv run pytest tests` uses its project.
- Paths relative to the workspace root do not need a `qa_assistant/` prefix:
  use `frontend/app.py` or `tests/test_schemas.py`, not
  `qa_assistant/frontend/app.py`. Relative paths in a terminal resolve from its
  current directory, which may change after `cd`.
- The repository root is the parent directory (`..`), so its files are outside
  the workspace Explorer. For example, its Makefile is `../Makefile`; it is
  separate from the assistant's Makefile.
- For local Python work, run `uv sync` from `qa_assistant/` and select the
  resulting `.venv` interpreter in VS Code. Configure the assistant's `.env`,
  not the repository-root `.env`; see **Configuration and deployment** below.

## Requirements

- Docker with Docker Compose and `make`.
- A Groq API key for the default model. LLM requests are sent to the configured
  provider; do not submit secrets or sensitive code.
- `curl` for the manual API examples below.
- Python 3.13 and `uv` for local tests, the CLI demo, or `make requirements`.

## Configuration and deployment

Run the commands in this README from `qa_assistant/`, the directory containing
this file. The repository root has a separate `.env.example` for TaxiFare; use
the template inside `qa_assistant/` for the assistant.

1. From `qa_assistant/`, create `.env` from its template if it does not exist:

   ```bash
   test -e .env || cp .env.example .env
   ```

2. Edit `.env` and set `GROQ_API_KEY`. For the default setup, it can contain:

   ```dotenv
   GROQ_API_KEY=<your_groq_api_key>
   LITELLM_MODEL=groq-gpt-oss
   PROXY_KEY=<your_local_litellm_master_key>
   MEILI_KEY=<your_local_meilisearch_master_key>
   EMBED_DIM=384
   CHAT_MODEL=groq:openai/gpt-oss-120b
   LANGSMITH_TRACING=false
   ```

   `PROXY_KEY` and `MEILI_KEY` have no built-in default: Compose refuses to
   start until both are set. Use long random values
   (`openssl rand -hex 24`).
   `CHAT_MODEL` is used for direct provider calls outside Docker. Inside
   Docker Compose, `LITELLM_MODEL` selects a model name from LiteLLM's
   `litellm/config.yaml`.
   Set both `PROXY_URL` and `PROXY_KEY` to use LiteLLM. If neither is set,
   the assistant uses `CHAT_MODEL` directly; setting only one is an error.
   Configuration is validated in `backend/api/assistant_api/core/config.py`.
   Workflow settings also use this file: `SUT_CHECKOUT_PATH`, `CATALOGUE_PATH`,
   and `WORKFLOW_DATABASE_PATH` default locally to the repository root,
   `qa_assistant/docs/data`, and `qa_assistant/.data/workflow.sqlite3`.
   The workflow creates the database parent directory when necessary. Docker
   Compose overrides these paths with `/sut`, `/catalogue`, and
   `/data/workflow.sqlite3`. Set `SUT_REVISION` optionally and `MAINTAINERS`
   to comma-separated usernames.
   `CHAT_MODEL` is optional and defaults to the value shown above.

   For an optional **development-only** account, set both `DEV_AUTH_USERNAME`
   and `DEV_AUTH_PASSWORD`. The username must contain 3–20 characters and the
   password at least 8 characters. The account is created only if the username
   does not already exist. Changing or removing these variables does not update
   or delete an existing account.

   `.env` is ignored by Git. Never commit API keys, passwords, or tokens.
   Tracing is disabled by default in `.env.example` and when the variable is unset.
   `LANGSMITH_TRACING=true` enables both LangChain tracing and LiteLLM's
   LangSmith success/failure callbacks. With credentials configured, these can
   send prompts and responses (ticket text, specification passages and test
   code) to LangSmith; consider their sensitivity. Set `LANGSMITH_TRACING=false`
   to disable both. Compose also aligns the legacy tracing flags with this
   setting. Recreate both services after changing the flag:
   `docker compose up -d --no-deps litellm assistant`. Unset defaults to false.

   LiteLLM's `detect_prompt_injection` callback applies a local, heuristic
   check to supported requests. It can miss attacks or reject legitimate text,
   so it is not a complete security boundary. Its rejection logs may contain
   the checked input. Changes to `litellm/config.yaml` require a LiteLLM restart.

   LiteLLM (`4000`) and Meilisearch (`7700`) are published on `127.0.0.1` only.
   Do not change this to a public interface without authentication in front.

3. Build and start the services:

   ```bash
   make build
   make up
   ```

4. Open [the Streamlit UI](http://localhost:8501), register, and sign in.
   The interactive API documentation is available at
   [assistant API docs](http://localhost:8000/docs) and
   [authentication API docs](http://localhost:8001/docs).

After changing `.env`, recreate the services to apply the new configuration:

```bash
docker compose up -d --force-recreate auth assistant streamlit
```

Recreating auth invalidates active tokens; sign in again. Persistent data is
retained in Docker volumes.

Compose runs `backend.api.authentication_api.main:app` and
`backend.api.assistant_api.main:app`, both with separate endpoint routers.
The Dockerfiles use generated requirements files under `backend/` and `frontend/`;
regenerate them with `make requirements` after changing dependencies.
Checkpoints created before the backend migration may contain old schema paths
and are not supported by the new layout.

### GitHub Projects webhook

The assistant accepts `POST /github/webhook` for an organization-level
GitHub Projects item event. Set `GITHUB_WEBHOOK_SECRET` to a long random secret
and `GITHUB_PROJECT_STATUS_FIELD_ID` to the node ID of that project's Status
field in `qa_assistant/.env`, then rebuild the assistant container. Both are
required; without them the endpoint responds with 503. The field ID identifies
one project's field, not a status option ID. Configure the GitHub App described
below to fetch issues for matching status changes.

```bash
docker compose up -d --build --no-deps assistant
docker compose logs -f assistant
```

To find the field ID, use GitHub's GraphQL API with permission to read the
organization's project. Replace the organization and project number:

```graphql
query {
  organization(login: "ORG") {
    projectV2(number: 1) {
      fields(first: 100) {
        nodes {
          ... on ProjectV2SingleSelectField { id name }
        }
      }
    }
  }
}
```

In the organization's webhook settings, choose the Projects v2 item event,
`application/json`, the same secret, and an HTTPS URL reachable by GitHub,
such as `https://example.com/github/webhook`. Localhost alone is not reachable
from GitHub. Automatic review status updates require organization **Projects:
Read and write** permission. See [GitHub's webhook event documentation](https://docs.github.com/en/webhooks/webhook-events-and-payloads#projects_v2_item).

For local development with Tailscale Funnel enabled on the tailnet, expose only
the webhook path (Tailscale strips the mount path before proxying):

```bash
tailscale funnel --bg --set-path=/github/webhook http://127.0.0.1:8000/github/webhook
tailscale funnel status
```

Use the HTTPS URL shown by `tailscale funnel status`, followed by
`/github/webhook`. The machine must remain online and connected to Tailscale.
The background configuration persists until disabled:

```bash
tailscale funnel --https=443 --set-path=/github/webhook off
```

Funnel's path restriction does not change the Docker port's existing network
exposure.

The endpoint verifies the signature and, when an issue's configured Status
field changes, reads the issue using the GitHub App. It logs the project, item,
issue, and field IDs plus the issue's repository and number, but not its title
or body by default. When provided, `status_change` contains the old (`from`)
and new (`to`) status option IDs and names from the webhook. A `null` value
means the option was unset; an absent key means the value was not provided,
and is logged as a warning rather than guessed. These are the values at the
time of the event, not a fresh query of the board; a delayed or redelivered
event may not reflect the current status. A `Draft` to `Backlog` change is
logged as a review transition match. Automatic review is disabled by default;
automatic comments require separate opt-in.

For temporary diagnostics, the entire fetched issue can be logged by starting
the assistant with `LOG_GITHUB_ISSUE_DETAILS=true`:

```bash
LOG_GITHUB_ISSUE_DETAILS=true docker compose up -d --build --no-deps assistant
docker compose logs -f assistant
```

The `GitHub issue details` log contains the node ID, number, title, body, URL,
open/closed state, and repository name. This is the adapter's current result,
not every field available from GitHub. The title and body may contain sensitive
information. To disable detail logging, unset the flag (including in `.env`
if configured there) and recreate the assistant:

```bash
docker compose up -d --force-recreate --no-deps assistant
```

Disabling it stops future detailed logs; existing logs remain in Docker.

When automatic review is disabled, or for other status changes, this POC waits
for the GitHub API lookup before responding. If configuration or lookup fails,
the endpoint responds with 503. GitHub marks a delivery as failed if the
response takes longer than 10 seconds, and does not automatically retry failed
deliveries; use the webhook's **Recent Deliveries** page to redeliver.
GitHub announced
[previous and current field values in project item webhooks](https://github.com/orgs/community/discussions/129854);
values missing from a delivery cannot be inferred.

#### Automatic GitHub issue reviews

After enabling the model-assisted review prerequisites described below, set
`GITHUB_REVIEW_ENABLED=true` in `.env` and rebuild the assistant. For matching
`Draft` to `Backlog` changes on an existing GitHub Issue, the webhook persists
the delivery to the workflow SQLite database and responds without waiting for
GitHub or the model. A background worker fetches and reviews the issue; the
result is available with the other reviews. GitHub draft issues (`DraftIssue`)
are not included.

The GitHub App needs organization **Projects: Read and write** and repository
**Issues: Read and write**. The project Status field must have a `Draft` option.
The repository must have the workflow labels `Not Started`, `Reviewing`,
`Needs Answers`, `Answers Provided`, `AI Approved`, `Review Error`,
`Human Approved`, and `Test Cases Written`. Other issue labels are preserved.

- A valid ticket gets `Reviewing` before review processing starts.
- When a review contains model or rule-based questions, `Needs Answers` and
  Project status `Draft` are applied after the review comment is posted.
  Disabled, failed, or uncertain comments do not trigger this update.
- A review without questions gets `AI Approved` without changing Project status.
  AI approval does not replace human review.
- A blocked or technically failed review gets `Review Error` and moves to `Draft`.

The assistant sets `Draft` even if someone changes the status during review.
Updates are persisted; an update is skipped if a newer review delivery for the
issue exists. Label and status changes are separate requests, so failures can
leave a partial update. Failed updates are logged and can be retried without
re-running the model after correcting the cause:

```bash
docker compose exec -T assistant python -c \
  'import sys; from backend.api.assistant_api.workflow.github_reviews import get_github_review_queue; print(get_github_review_queue().retry_update(sys.argv[1]))' \
  '<delivery-id>'
```

Failures before `Reviewing` is set prevent the review from starting; redeliver
the failed webhook after fixing the cause. Invalid ticket formats use the
existing format-reminder flow and are not labelled as model reviews.

```bash
docker compose up -d --build --no-deps assistant
docker compose logs -f assistant
```

Issue titles must start with `TX-<number>:`. The body must contain nonempty
`### Story` and `### Reference` sections and a `### Acceptance criteria`
section with at least one valid checkbox criterion. For example:

```markdown
### Story
As a client, I want clear validation errors.

### Acceptance criteria
- [ ] AC-101-1: Invalid inputs return a validation error.

### Reference
- [§5.1 Specification](https://example.com/functional-spec)
```

The body may begin with a matching `## TX-<number>: ...` heading. Required
headings must not be repeated; malformed or duplicate criteria are rejected.
Reference must include at least one `§` section number and an HTTP(S) URL with a
fully qualified host. Replace the example URL with the actual specification
URL. The format check validates the URL's syntax, not whether the link exists
or is accessible. Module and priority are not provided by this template.

The format is checked before review services are initialized: an invalid
ticket does not trigger a model or retrieval call or consume model tokens. The
job is marked failed and a format-reminder comment is queued. To post that
comment, enable `GITHUB_REVIEW_COMMENT_ENABLED` as described below. Once the
ticket is fixed, move it from Draft to Backlog again, or redeliver the failed
webhook; editing the issue alone does not request a new review.

The worker fetches the issue when it processes the job, so edits between the
event and the fetch can affect the review. The parsed ticket snapshot and
delivery ID are stored in the workflow database and reused after a restart.
Treat the database as containing issue text; existing review reports can also
contain this text. The configured model provider and, if enabled, LangSmith
receive the review inputs as described below.

Repeated delivery IDs do not create another review. Interrupted work is
resumed, though a model call interrupted by a crash may be repeated. A failed
lookup or invalid template is logged as a failed job; after fixing the issue,
redeliver the same webhook to retry it. A review reported as `blocked` is
stored as a completed job with a blocked review; a new transition is needed to
request another review. The worker uses a file lock next to the SQLite database
and requires a Unix-like runtime (including the provided Linux container).
Keep the workflow database on a persistent volume and use one shared filesystem
for processes sharing that database.

#### GitHub review comments

Set `GITHUB_REVIEW_COMMENT_ENABLED=true` in `.env` and recreate the assistant
to post future model assessments and invalid-format reminders as comments on
their GitHub issues. The GitHub App needs **Issues: Read and write** permission.
Review comments include the
assessment summary, findings, clarification questions, review notes and available
specification references; they are marked as AI-generated drafts requiring
human review. Blocked reviews are not posted. Disabling the flag stops pending
comments from being sent; reenabling it resumes them. Before posting a format
reminder, the worker checks the issue again and skips the comment if the format
has already been fixed.

Review and comment jobs are saved separately. Repeated deliveries do not post
duplicate comments. If the process stops during a comment request or GitHub
returns an ambiguous error, the comment state becomes `uncertain` and is
**not** retried automatically: check the issue before any manual retry. Failures
before posting are marked `failed`; redeliver the webhook to requeue a failed
format reminder. Existing
reviews are not automatically backfilled when the flag is enabled; queue a
specific completed review by its webhook delivery ID:

```bash
docker compose exec -T assistant python -c \
  'import sys; from backend.api.assistant_api.workflow.github_reviews import get_github_review_queue; print(get_github_review_queue().enqueue_comment(sys.argv[1]))' \
  '<delivery-id>'
```

The command does not retry `uncertain` or `posted` comments. Review inputs and
outputs may contain sensitive information; GitHub comments are visible to
everyone who can read the issue.

### GitHub issue adapter

`backend/adapters/github/issues.py` can read an issue using the webhook's
`projects_v2_item.content_node_id` and explicitly post comments. It authenticates
as a GitHub App installation with [PyGithub](https://pygithub.readthedocs.io/en/latest/examples/Authentication.html),
which obtains and refreshes installation tokens.

#### Register and install the GitHub App

The existing organization webhook continues receiving project events separately;
do not disable it. The adapter uses the App to read issues received through
that webhook.

1. In GitHub, open **Your organizations** > your organization > **Settings** >
   **Developer settings** > **GitHub Apps** > **New GitHub App**. You need
   permission to register an app for that organization.
2. Fill in the registration form:
   - **GitHub App name:** choose a unique name, such as `taxifare-qa-assistant`.
   - **Homepage URL:** use the project repository URL, for example
     `https://github.com/TaxiFare/TaxiFare`.
   - **Redirect URI:** leave empty. Leave wildcard matching, **Request user
     authorization (OAuth) during installation**, and **Enable Device Flow**
     disabled. Leave **Expire user authorization tokens** at its default;
     user tokens are not used.
   - **Setup URL:** leave empty; leave **Redirect on update** disabled.
   - **Webhook:** deselect **Active**. Leave the app webhook URL and secret
     empty; the existing organization webhook remains active.
   - **Repository permissions:** set **Issues** to **Read and write**. Set
     organization **Projects** to **Read and write** for review status updates.
     **Metadata** remains at GitHub's required read-only setting. Leave
     other repository, organization, account, and enterprise permissions at
     **No access** unless needed for another purpose.
   - **Subscribe to events:** do not select additional events.
   - **Where can this GitHub App be installed?** Select **Only on this account**.
3. Click **Create GitHub App**. Record its **Client ID** from the app settings;
   this is not the numeric App ID or a client secret.
4. On the app's settings page, choose **Install App** > **Install** next to
   the organization. Select **Only select repositories**, choose the
   repositories containing the issues, and confirm **Install**. An
   organization administrator may need to approve installation.
5. Open the installed app's **Configure** page. The number at the end of the
   installation settings URL, such as `/settings/installations/123456`, is
   the **installation ID**. It is not the App ID or client ID.
6. In the app settings, open **Credentials** > **Key pairs** > **New key**
   (or **Private keys** > **Generate a private key** in the older UI).
   GitHub downloads a PEM file. Open it locally in a text editor; do not paste
   its contents into chat or commit it.

#### Configure the assistant

In `qa_assistant/.env`, add the client ID, installation ID, and the complete
contents of the downloaded PEM file:

```dotenv
GITHUB_APP_CLIENT_ID="your-client-id"
GITHUB_APP_INSTALLATION_ID="123456"
GITHUB_APP_PRIVATE_KEY='-----BEGIN RSA PRIVATE KEY-----
paste all original key lines here
-----END RSA PRIVATE KEY-----'
```

Replace the example key with the exact downloaded content, including its
original header, footer, and line breaks. Keep the single quotes around the
entire multiline value. Alternatively, a double-quoted single-line value may
use `\n` between key lines. Do not share or log the key or tokens. `.env` is
Git-ignored, but environment variables can still be exposed through container
inspection and diagnostics. Keep or remove the downloaded PEM securely according
to your key-management needs; the running adapter reads the environment value,
not the file.

From `qa_assistant/`, rebuild and recreate the assistant to apply the settings:

```bash
docker compose up -d --build --no-deps assistant
```

Rebuilding does not verify the GitHub App credentials. A real lookup can be
tested by calling the adapter for an accessible issue, as shown below, or by
changing an issue's configured Status field on the project board.

```python
from dotenv import load_dotenv
from backend.adapters.github.issues import GitHubIssueAdapter

load_dotenv()
adapter = GitHubIssueAdapter.from_env()
issue_node_id = "<issue node ID from webhook>"
try:
    issue = adapter.get_by_node_id(issue_node_id)
    # Explicitly call adapter.create_comment(issue, body) to post a comment.
finally:
    adapter.close()
```

The result includes the node ID, number, title, body, URL, issue state, and
repository `name_with_owner`. The issue state (`OPEN` or `CLOSED`) is distinct
from the project board's Status field. Lookup errors raise `GitHubIssueError`.
`create_comment` returns the comment URL and is not retried automatically; if
a network error occurs, check the issue before retrying to avoid duplicate
comments. The webhook uses the adapter for matching status changes but does not
invoke the review workflow or post comments. Creating an adapter does not make
a GitHub API request or post a comment.

### Shared backend clients

Use the factories in `backend/api/assistant_api/core/clients.py` when adding
Meilisearch or Redis functionality:

```python
from backend.api.assistant_api.core.clients import (
    create_meili_client,
    create_redis_client,
)

meili = create_meili_client()
redis_client = create_redis_client()
```

Each call creates a client using the validated environment settings. Configure
both `MEILI_URL` and `MEILI_KEY` for Meilisearch, and `REDIS_URL` for Redis;
missing settings raise an error. Reuse clients within their owning service's
lifecycle and close the Redis client when finished. Creating a client does not
verify that the service is reachable. These synchronous clients are intended for
synchronous code; avoid blocking the event loop in async routes.

### Assistant logging

The assistant configures its `qa_assistant` logger at startup and writes JSON
records to standard error. Set `LOG_LEVEL` to `DEBUG`, `INFO`, `WARNING`,
`ERROR`, or `CRITICAL` (default: `INFO`). Uvicorn and other services keep their
own logging configuration.

Use the shared `qa_assistant` logger for application events. Messages and the
optional `operation` and `error_type` fields must contain only non-sensitive
information: never log code, prompts, tokens, credentials, or exception text.
Other `extra` fields and exception tracebacks are not included in these JSON
records. The existing HTTP error responses may still contain exception text;
the logging format does not change those responses.

## Using the assistant

After signing in, select a feature in the sidebar. For **Code analysis** or
**Complete pipeline**, enter Python application code; for **Test generation**,
enter a function; for **Test explanation**, enter a pytest test. Select
**Submit** to see the result. **Chat** provides a conversational interface, and
**History** shows previous entries for the signed-in user.

The complete pipeline generates and explains tests only when its analysis marks
the code as optimal. Use code containing a function or named lambda: if the
analysis marks code without one as optimal, the pipeline returns HTTP 422
instead of generating a test. Generated tests are returned as text, not run by
the assistant; review and run them separately.

## Ticket review

`POST /reviews` prepares a review of a catalogue ticket by reading its
acceptance criteria, citing the specification sections named by the ticket,
and listing existing tests without running them. The tracker is simulated:
tickets come from `docs/data/`, not GitHub. An optional `issue_number` is
recorded, but does not fetch a GitHub issue.

`tickets.csv` includes a `spec_sections` column with references such as
`§5.1 | §5.2`; an empty value means no section is specified. The workflow
reads these references from the CSV.

By default this is early processing: it does not call a model or assess
coverage. Set `RAG_ENABLED=true` and `LLM_REVIEW_ENABLED=true` in `.env`,
run `make rag-up` and `make ingest`, then rebuild and restart the assistant
and UI (`docker compose up -d --build assistant streamlit`) to enable
model-assisted review.
The model reviews the ticket title, story and acceptance criteria against retrieved
specification excerpts and, when available, relevant completed GitHub tickets.
Completed tickets are historical context, not authoritative requirements; only
specification passages can support a cited contradiction. It reports possible ambiguity, missing information and
contradictions as findings with clarification questions; cited spec passages
are shown with their provenance. Test code is not sent to the model, and no
test cases or coverage judgments are generated. LangSmith callbacks may also
receive the model inputs. Findings are drafts for human review; no findings
does not prove a ticket is correct or complete, especially when specification
context is missing. Model errors block the review. Re-run `make ingest` after
source changes. Rule-based ambiguity detection uses a short phrase list; an
unflagged criterion is not necessarily clear.

The model receives explicit zero-based specification passage indices. Invalid
criterion or specification references are rejected rather than silently
discarded; the worker retries once with a validation reason and bypasses the
proxy cache. A second invalid response blocks the review. Both attempts can
consume model tokens. Logs contain validation codes, not model output.

For an exploratory local-model comparison of the actual live retrieval context
and the complete specification, start Meilisearch and ingest the current data,
start an OpenAI-compatible local server with `qwen3-14b-mlx`, and run
`make eval-review`. The command calls the local server directly, disables
LangSmith tracing, and defaults to TX-101. The JSON includes findings, citation
validation errors, character counts, timing and token usage when provided by
the server. The full spec is sent as one passage. Findings require human
assessment; the command does not compute review quality scores. It exits
nonzero if either assessment has invalid citations. To select a different
ticket or local model, use for example
`make eval-review EVAL_REVIEW_ARGS="--ticket TX-109 --model qwen3-14b-mlx"`.

### Experimental Docker local model

The optional `local-llm` profile serves Qwen3.5-4B Q4_K_M with llama.cpp on CPU.
Start it with `make local-llm-up`; the first start downloads approximately
2.7 GB of weights into a persistent Docker volume. Check readiness with
`docker compose ps local-llm`. The server is not published to the host and has
no API authentication: only trusted containers should join the application
network. It uses one inference slot, 8,192 context tokens, six CPU threads and
thinking disabled. On Docker Desktop for macOS, inference does not use Metal.

To try the model in the UI, set `LITELLM_MODEL=local-review` in `.env`, enable
the review prerequisites (`RAG_ENABLED=true`, `LLM_REVIEW_ENABLED=true`, a
running RAG stack and current ingestion), then recreate LiteLLM and the
assistant and UI with `docker compose up -d --build --no-deps litellm assistant streamlit`. This model
selection also affects the assistant's other LLM features. The default remains
`groq-gpt-oss`. Set `LANGSMITH_TRACING=false` before recreating the services
if inputs and outputs must not be sent to LangSmith. The UI allows up to 600
seconds for assistant POST requests when `local-review` is selected; other
models retain the normal 120-second timeout.

For an exploratory comparison without switching the UI's model, run
`make eval-local-llm` after starting the local model and RAG services. It runs
in a temporary assistant container with tracing disabled, calls the model
server directly, and uses an isolated review database. Pass a different dev
ticket using `EVAL_REVIEW_ARGS="--ticket TX-109"`. It does not evaluate
human-judged answer quality or use the held-out reference set.

| Resulting status         | Meaning                                                                        |
| ------------------------ | ------------------------------------------------------------------------------ |
| `awaiting_assessment`    | Inputs are prepared or a model draft is ready; human assessment is required.   |
| `awaiting_clarification` | A rule or model finding needs human clarification.                              |
| `blocked`                | The ticket is unknown, a required source is unavailable, or processing failed. |

For repeated review requests, an `Idempotency-Key` returns the same review for
the same user and request. The workflow reads the specification, `../tests`,
and the ticket catalogue through an allowlisted reader. Held-out evaluation
data is not mounted into the container.

To run a local simulated review of TX-101, TX-109 and TX-999 without a server
or model call:

```bash
make demo
```

The **Ticket review** and **Monitoring** pages are available in the Streamlit
sidebar after signing in.

The legacy Code analysis, Test generation, Test explanation and Complete
pipeline pages are hidden by default. To show them, set
`DISPLAY_LEGACY_POC_FEATURES=true` in `.env` and recreate the Streamlit
container (`docker compose up -d --force-recreate streamlit`). Valid values
are `true` and `false`; for a local Streamlit process, export the variable
in its environment. Their endpoints remain available and are grouped under
**Legacy POC Features** in the assistant API documentation regardless of this flag.

In **Ticket review**, expand a model finding's evidence to mark it helpful or
not helpful. Standalone ticket-named specification sections are not shown as
model findings. Each user can change their vote; the counts
and their selection are saved in SQLite. Reopen a review from **Recent reviews**
(up to 50). Repeated evidence in different findings is rated separately.
These votes are human feedback, not an automatic relevance score. Evidence is
retrieved from Meilisearch using the model-selected indices and recorded chunk
identities. The returned excerpt is checked against what the model saw; missing
or changed chunks and an unavailable index produce an error, not a stored-text
fallback. Reviews created before source indices were saved cannot use this
lookup.

The authenticated `GET /reviews/{review_id}/feedback` returns counts and the
current user's vote for each rated source. To submit a vote, `POST` to the same
path with `target_type` (`citation` or `evidence`), zero-based
`citation_index`, `finding_index` (null for a citation), `helpful` (boolean),
and `expected`: the displayed object from `report.citations` for a citation,
or the complete object from `report.ticket_assessment.findings` for evidence.
If the displayed object has changed, the API returns 409; reload the review
before voting. Votes for an earlier source or finding are not counted against
its replacement.

## Documents

Document edits create immutable revisions; deletion marks a document as
deleted while retaining its revisions. Changes are recorded in an append-only
audit log. Only usernames in `MAINTAINERS` can add, edit or delete documents;
any authenticated user can read documents, revisions and audit events.

Reviews cite the stored revision matching `../docs/FUNCTIONAL_SPEC.md` in the
checkout. Editing a document through the API does not change that file or what
the workflow reads from it. Deleting the stored specification blocks new
reviews rather than automatically restoring it.

## Makefile commands

| Command             | Purpose                                                                             |
| ------------------- | ----------------------------------------------------------------------------------- |
| `make help`         | Show available commands.                                                            |
| `make build`        | Build service images.                                                               |
| `make up`           | Start services and display their local URLs.                                        |
| `make rag-up`       | Start Meilisearch, its index setup and the TEI embedding server (`rag` profile).    |
| `make down`         | Stop and remove the Compose containers and network; retain volumes.                 |
| `make rebuild`      | Stop, rebuild, and start the services, then display their local URLs.               |
| `make logs`         | Follow service logs.                                                                |
| `make tests`        | Build and run the test suite, then stop the auth and assistant services on success. |
| `make requirements` | Resolve dependencies and regenerate service requirements files.                     |
| `make demo`         | Run the simulated ticket review demo locally.                                       |
| `make monitoring`   | Start Prometheus.                                                                   |

`make tests` starts the auth and assistant services and stops them after a
successful run, including if they were already running. A failing run may leave
them running.

`make up` and `make rebuild` display URLs after Compose starts the services;
this does not verify that every model request will succeed. TEI and Redis are
available only within the Docker network.

### Optional retrieval stack (`rag` profile)

`make up` starts only what the assistant needs today: auth, assistant,
Streamlit, LiteLLM and Redis. Meilisearch, its index setup and the TEI
embedding server are in the `rag` profile and start with `make rag-up` (the first
start downloads the embedding model). The assistant does not wait for them; the
embedding route of LiteLLM works only while TEI is running.

The default TEI image is the pinned x86_64 CPU build. On Apple Silicon or other
aarch64 hosts, set `TEI_IMAGE` in `.env` to the arm64 tag shown in
`.env.example` rather than running the x86_64 image under emulation. The arm64
tag comes from the upstream image table and has not been pulled in this
repository's CI.

### Retrieval: ingestion and search

By default, retrieval is lexical: Meilisearch matches exact words, one search per query term,
and a chunk's score adds the weights of the terms it contains (rare terms weigh
more), so one word missing from the index does not hide the results. Embeddings
are not stored in Meilisearch; each document opts out of the index's
user-provided embedder (`_vectors: null`). Start the stack and fill the index:

```bash
make rag-up    # Meilisearch, index setup, TEI
make ingest    # run on the host against http://localhost:7700
```

`make ingest` is safe to repeat: chunk ids are built from the source and its
version, so unchanged content is written again as the same documents.
Set `MEILI_URL_HOST` if Meilisearch is published elsewhere. It prints a JSON
summary (counts, notes and errors only, never document text) and exits non-zero
when a source could not be read.

| Source | Chunk | Version |
| --- | --- | --- |
| `docs/FUNCTIONAL_SPEC.md` | one per numbered section, its own text only | revision number from the document store |
| GitHub Project `Done` issues | one per ticket and one per criterion; issue comments are excluded | hash of issue content |
| `tests/*.py` | one per test, fixture and helper, decorators included | hash of the file; the checkout commit is stored as `sha` |

Rules the ingestion follows:

- It reads only through the source allowlist (`build_reader` in
  `workflow/factory.py`). It never walks `docs/data`, and a held-out file or an
  `REF-` identifier in a chunk stops the run (`HeldOutDocument`).
- An edited source adds new chunks and flags the older ones as not current;
  a deleted document or a removed test file is flagged as deleted. Search
  returns only current, not deleted chunks.
- `tickets.csv` and `user_stories.md` are not indexed. The CSV remains available
  for the simulated ticket catalogue and retrieval evaluation.
- Ticket spec sections are stored for display but are not searchable.

For ingestion alone, the configured GitHub App needs organization **Projects:
Read-only** and repository **Issues: Read and write** permissions. Automatic
review status updates need **Projects: Read and write**. Set
`GITHUB_PROJECT_STATUS_FIELD_ID` to the Project's Status field ID and enable
`RAG_ENABLED`. On assistant startup, each matching status webhook, and hourly,
the worker lists the Project's non-archived `Done` issues and synchronizes their
ticket and criterion chunks. `make ingest` also performs this synchronization
when the status field is configured; otherwise it reports that it was skipped.
The Project field identifies the Project; no issue comments are indexed.

Only issues matching the required ticket template are indexed. An invalid Done
issue is excluded and, when `GITHUB_REVIEW_COMMENT_ENABLED=true`, receives a
format reminder. Each unchanged invalid issue is warned at most once; an
ambiguous comment delivery is not retried automatically. After correction it
is reconsidered on the next sync. A full Project listing must succeed before
old CSV ticket chunks are deleted. If an issue leaves Done or is removed from
the Project, its ticket chunks are excluded from search. Spec and test chunks
are not deleted by the GitHub synchronization.

To attach candidate passages to review reports, set `RAG_ENABLED=true` in `.env`
(this requires `MEILI_URL` and `MEILI_KEY`) and recreate the assistant. Each
criterion then lists up to three specification passages and three test
candidates with their source, version, `sha` and lines. They are retrieved using
the criterion wording and are **candidates, not evidence**: coverage
is still reported as `uncertain` until the assertions are inspected. If the
search service is unreachable, the review continues and a note says so.
Search results are not restricted to the sections named by the ticket: a
referenced section can itself refer to another section. If a ticket names no
sections, specification retrieval is skipped.

Model-assisted reviews also retrieve up to three relevant Done tickets, excluding
the ticket being reviewed. These are sent as historical context, and their
issue links appear in the report and GitHub review comment. They are not spec
citations and do not by themselves establish correctness or test coverage.

#### Experimental TEI hybrid retrieval

Compare both methods against the same live index and dev tickets, without
changing the index or running an LLM:

```bash
make rag-up
make ingest
make eval-hybrid
make eval-hybrid EVAL_HYBRID_ARGS=--json  # includes missed and no-reference cases
```

The evaluation uses a temporary assistant container with the current local code.
It requires the assistant image, Meilisearch and TEI; it fails if the live spec
index differs from the current file. The held-out reference set is not used.

To opt into hybrid spec retrieval in the workflow, set `RAG_ENABLED=true` and
`RAG_HYBRID_ENABLED=true` in `.env`, then rebuild and recreate the assistant
(`docker compose up -d --build assistant`). The default for the hybrid flag is
`false`; test retrieval stays lexical. Compose supplies the internal `TEI_URL`;
outside Compose, configure that URL and `EMBED_DIM` (384 for the bundled model).

Hybrid retrieval combines the lexical top five and TEI cosine top five using
equal-weight reciprocal rank fusion (k=60). It calls local TEI directly, not
LiteLLM, using the BGE query prefix and truncating inputs to the model's token
limit. Current spec embeddings are cached in memory per assistant process;
changed chunks and changes in TEI's reported model identity invalidate the
cache. This assumes TEI reports a changed identity when its model changes.
An unavailable TEI does not silently fall back to lexical: as with other
retrieval failures, the review records a retrieval-unavailable note and attaches
no passages. Dense retrieval has no relevance threshold and may return
irrelevant passages for unrelated queries.

The index tests also run against a real Meilisearch when
`MEILI_TEST_URL` and `MEILI_TEST_KEY` point to a disposable instance; otherwise
those cases are skipped. Retrieval measurements and their limitations are in
[`docs/evaluation_sheet.md`](docs/evaluation_sheet.md).

The RAG retrieval evaluation workflow runs on pull requests, every Monday at
03:17 UTC, and through GitHub Actions' manual trigger. It ingests into a fresh
Meilisearch service and runs `make eval-live`; results appear in the job summary
and as an artifact retained for 30 days. Scheduled and manual runs require the
workflow to be present on the default branch. The job reports measurements but
does not enforce a recall or MRR threshold or evaluate LLM review quality.

### Model fallback

`router_settings.fallbacks` in `litellm/config.yaml` retries `groq-gpt-oss` on
`groq-gpt-oss-120b`. The proxy reports this in the
`x-litellm-attempted-fallbacks` response header; the assistant counts it in the
`qa_llm_fallbacks` metric (also shown as `fallbacks` in the monitoring summary)
and logs `served_model`. Token counts and cost are still labelled with the
requested model name.

### Optional monitoring

Start the application with `make up`, then start Prometheus with
`docker compose --profile monitoring up -d prometheus`.
Its UI is available at [http://localhost:9090](http://localhost:9090), bound
only to localhost. Its data is retained in the `prometheus_data` volume.
Prometheus scrapes the assistant at `/metrics`, which is unauthenticated and
contains aggregate counts. HTTP request metrics and completed review outcomes
are recorded, as are LLM calls and available token usage. Set both
`LLM_INPUT_COST_PER_MTOK` and `LLM_OUTPUT_COST_PER_MTOK` to estimate model
costs. The authentication service is not currently monitored.
RAG retrieval metrics track individual searches by kind and outcome
(`success`, `empty`, `error`), search latency and the number of returned
passages. The Monitoring page shows process totals and a per-kind breakdown.
Counts are before the review workflow selects, validates or truncates passages; they do
not measure retrieval relevance or LLM context size. Ingestion and standalone
evaluation commands run separately and are not included in the API's totals.
API counters reset when the assistant process restarts; Prometheus retains
scraped history in its volume.

## Services and endpoints

| Service   | Port | Method and path                          | Purpose                                                       |
| --------- | ---- | ---------------------------------------- | ------------------------------------------------------------- |
| Streamlit | 8501 | `GET /`                                  | Web interface.                                                |
| Auth      | 8001 | `POST /signup`                           | Register with `username`, `password`, and `password_confirm`. |
| Auth      | 8001 | `POST /login`                            | Authenticate and obtain a bearer token.                       |
| Auth      | 8001 | `GET /verify`                            | Verify a bearer token.                                        |
| Assistant | 8000 | `POST /analyze`                          | Analyze `code`.                                               |
| Assistant | 8000 | `POST /generate_test`                    | Generate a test for `function`.                               |
| Assistant | 8000 | `POST /explain_test`                     | Explain a pytest `test`.                                      |
| Assistant | 8000 | `POST /full_pipeline`                    | Analyze `code` and, if optimal, generate and explain tests.   |
| Assistant | 8000 | `POST /chat`                             | Chat using `message` and a user-specific thread.              |
| Assistant | 8000 | `POST /history`                          | Retrieve a user's history by type.                            |
| Assistant | 8000 | `GET /tickets`                           | List catalogue tickets.                                       |
| Assistant | 8000 | `GET, POST /reviews`                     | List or request reviews.                                      |
| Assistant | 8000 | `GET /reviews/{review_id}`               | Retrieve a review.                                            |
| Assistant | 8000 | `GET /reviews/{review_id}/findings/{finding_index}/evidence` | Resolve model-selected evidence from Meilisearch. |
| Assistant | 8000 | `GET, POST /reviews/{review_id}/feedback` | Read citation feedback counts or save a vote.                |
| Assistant | 8000 | `GET, POST /documents`                   | List or add documents.                                        |
| Assistant | 8000 | `PUT, DELETE /documents/{document_id}`   | Edit or delete a document.                                    |
| Assistant | 8000 | `GET /documents/{document_id}/revisions` | List document revisions.                                      |
| Assistant | 8000 | `GET /audit`                             | List document audit events.                                   |
| Assistant | 8000 | `GET /monitoring/summary`                | Get monitoring totals.                                        |
| Assistant | 8000 | `GET /metrics`                           | Prometheus metrics; no authentication.                        |

Except `/metrics`, assistant endpoints require `Authorization: Bearer <access_token>`.
Document changes additionally require a username in `MAINTAINERS`.
Review and document writes accept an optional `Idempotency-Key` header, but
document deletion does not currently enforce key reuse conflicts, and
document writes that make no change do not reserve new keys.
For requests with `session_id`, use the authenticated username; chat requires
`config.configurable.thread_id` to equal `chat:<username>`. Tokens expire after
eight hours.

Compose also starts LiteLLM at `4000`, Meilisearch at `7700`, TEI embeddings,
and Redis. The assistant sends LiteLLM model requests through
`http://litellm:4000/v1`; LiteLLM uses Groq and local TEI based on
`litellm/config.yaml`. Meilisearch creates the `qa_rag` index with
384-dimension user-provided embeddings. RAG ingest and retrieval endpoints are
not implemented by this infrastructure layer yet.

Before model calls, invalid Python syntax returns HTTP 422; test generation
requires a function or named lambda, test explanation requires a pytest test,
and the complete pipeline rejects test code. The pipeline checks for a
function or named lambda after analysis when generation is needed.

## Testing

### Automated tests

```bash
make tests
```

The suite includes mocked agent tests and Docker service integration tests.
Live LLM integration tests are disabled by default; to enable them, configure
the provider key and run:

```bash
RUN_LLM_CONTAINER_TESTS=true make tests
```

These live tests call the provider and may incur costs. For local Python tests,
install the project dependencies with `uv sync`, then run `uv run pytest tests`.
CI runs these tests separately from the TaxiFare suite, using this project's
Python 3.13 environment. Container and live LLM tests remain disabled in CI.

### TailScale connection test

The [TailScale connection test](../.github/workflows/tailscale_connection_test.yml)
runs on pull requests targeting `main`. It connects to a contributor's
running services over Tailscale, logs in, verifies the token, and calls the
assistant's `/analyze` endpoint. The workflow selects the host using
`github.actor`, the account that triggered the run:

| GitHub account | Repository secrets                                                      |
| -------------- | ----------------------------------------------------------------------- |
| `serhatgemici` | `SERHAT_TS_HOST`, `SERHAT_TS_OAUTH_CLIENT_ID`, `SERHAT_TS_OAUTH_SECRET` |
| `salarhp`      | `SALAR_TS_HOST`, `SALAR_TS_OAUTH_CLIENT_ID`, `SALAR_TS_OAUTH_SECRET`    |

Each contributor should provide their own host and Tailscale OAuth credentials
as **repository secrets**, under **Settings > Secrets and variables > Actions**.
The host secret is the machine's Tailscale hostname or IP address, without a
scheme or port. The OAuth credentials must allow the runner to join the
appropriate tailnet with `tag:ci` and reach that host.

Keep the services reachable over Tailscale when the workflow runs. Never commit secret values.

Only the accounts listed above are supported; adding another contributor
requires updating the workflow's actor mapping as well as adding their
repository secrets. GitHub does not provide repository secrets to workflows
triggered by pull requests from forks, so this test cannot authenticate in
that case.

### Manual API smoke test

Start the services as described above. The examples below use `demo_user`;
choose another username if it is already registered, and use that same username
in every `session_id` and chat `thread_id`. Replace `<YOUR_PASSWORD>` with a
password of at least eight characters. Use a throwaway local password: these
commands can be recorded in shell history.

1. **Signup**

   ```bash
   curl -sS -X POST http://localhost:8001/signup \
     -H 'Content-Type: application/json' \
     -d '{"username":"demo_user","password":"<YOUR_PASSWORD>","password_confirm":"<YOUR_PASSWORD>"}'
   ```

   Expect `{"status":"created"}`. An existing username returns HTTP 409.

2. **Login**

   ```bash
   curl -sS -X POST http://localhost:8001/login \
     -H 'Content-Type: application/json' \
     -d '{"username":"demo_user","password":"<YOUR_PASSWORD>"}'
   ```

   Copy `access_token` from the response into `TOKEN` in the same shell:

   ```bash
   printf 'Access token: '
   read -rs TOKEN
   printf '\n'
   ```

   The commands below use Bash syntax and the token stored in `TOKEN`.

3. **Analyze**

   ```bash
   curl -sS -X POST http://localhost:8000/analyze \
     -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"session_id":"demo_user","code":"def add(a, b):\n    return a + b"}'
   ```

   Expect `is_optimal`, `issues`, and `improvements`.

4. **Test generation**

   ```bash
   curl -sS -X POST http://localhost:8000/generate_test \
     -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"session_id":"demo_user","function":"def add(a, b):\n    return a + b"}'
   ```

   Expect a `test` string containing generated pytest code.

5. **Test explanation**

   ```bash
   curl -sS -X POST http://localhost:8000/explain_test \
     -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"session_id":"demo_user","test":"def test_add():\n    assert 1 + 2 == 3"}'
   ```

   Expect an `explanation` string.

6. **Complete pipeline**

   ```bash
   curl -sS -X POST http://localhost:8000/full_pipeline \
     -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"session_id":"demo_user","code":"def add(a, b):\n    return a + b"}'
   ```

   Expect an analysis. When `is_optimal` is true, the result also contains
   `analysis`, `test`, and `explanation`; otherwise only the analysis is returned.

7. **Chat with memory**

   ```bash
   curl -sS -X POST http://localhost:8000/chat \
     -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"message":"My favorite color is blue.","config":{"configurable":{"thread_id":"chat:demo_user"}}}'

   curl -sS -X POST http://localhost:8000/chat \
     -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"message":"What is my favorite color?","config":{"configurable":{"thread_id":"chat:demo_user"}}}'
   ```

   Both responses contain `response.response`. The second should use the first
   message as context; verify the stored messages through history as well.

8. **History**

   ```bash
   curl -sS -X POST http://localhost:8000/history \
     -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"session_id":"demo_user","history_type":"chat"}'
   ```

   Expect the chat messages in `history`. Other `history_type` values are
   `analyze`, `generate`, `explain`, and `pipeline`. In Streamlit, select
   **History**, choose a type, and click **Show history**. Entries are shown
   newest first with their UTC timestamps and a **Raw** expander. Older entries
   created before timestamps were added may not have one.

### Standalone demo

With the provider configured in `.env`, `uv run python -m tests.demo` runs a
direct chain and chat demonstration. It calls the model without using the
HTTP API and runs independently of the Docker services.

## Data and deployment notes

Docker volumes `auth_data` and `history_data` retain password hashes and
LangGraph history, including submitted content and responses, across container
restarts and `make down`. Existing in-memory data is not migrated.
**`docker compose down -v` deletes these volumes.** The application does not
encrypt them; treat the volumes and backups as sensitive.

Sessions remain in memory and are not shared between workers. Restarting auth
invalidates active tokens, so users must sign in again. Outside Docker, user
and checkpoint stores remain in memory unless `AUTH_DATABASE_PATH` and
`CHECKPOINT_DATABASE_PATH` point to SQLite files in existing directories.

Reviews, document revisions and audit events are stored in
`workflow.sqlite3` in the `history_data` volume, or at
`qa_assistant/.data/workflow.sqlite3` by default outside Docker. Override this
with `WORKFLOW_DATABASE_PATH`. `make` passes the current Git commit as
`SUT_REVISION`; inspected test files are also identified by content hashes, so
uncommitted changes may differ from that commit.

The Streamlit entry point is `frontend/app.py`; UI modules are in `frontend/streamlit_ui/`.
Editor inputs remain available while navigating within a session; **Clear**
empties the current editor without removing its result.

The exposed ports and bearer tokens without TLS are intended for local use, not
production deployment.

## Troubleshooting

- **Services do not start:** Confirm Docker is running and ports 8000, 8001,
  and 8501 are available. Run `docker compose ps` and `make logs` to inspect
  service status and logs. Health checks confirm the APIs respond, not that
  model requests will succeed.
- **Authentication fails:** An existing username returns HTTP 409 on signup.
  An HTTP 401 may mean the credentials are invalid or the token expired or
  was invalidated by an auth restart; sign in again. HTTP 403 on assistant
  requests indicates a `session_id` or chat thread that does not match the
  signed-in user.
- **Assistant cannot reach authentication:** HTTP 503 indicates the auth
  service could not be reached; HTTP 502 indicates an invalid or unsuccessful
  response from it. Check the service status and logs.
- **Model requests fail:** Check the provider key, `CHAT_MODEL`, provider
  availability, and the assistant logs. Recreate services after changing
  `.env`. Avoid sharing secrets or sensitive request contents when sharing logs.
