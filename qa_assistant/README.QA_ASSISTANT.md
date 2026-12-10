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

The tree below shows the project structure, excluding `.gitkeep` placeholders.

```text
qa_assistant/
├── .dockerignore
├── .env.example                         # Assistant configuration template
├── .gitignore
├── .python-version
├── .vscode/
│   └── settings.json
├── Dockerfile.test
├── Makefile
├── README.QA_ASSISTANT.md
├── docker-compose.yml
├── docs/
│   └── data/
│       ├── draft_roadmap.md
│       ├── evaluation_sets/
│       │   └── reference_cases.csv
│       ├── project_brief.md
│       ├── proposals/
│       │   ├── original_brief.pdf
│       │   ├── proposal_salar_01.12.md
│       │   └── proposal_serhat_25.11.md
│       ├── source_documents/
│       │   ├── team_context.md
│       │   └── user_stories.md
│       └── tabular_data/
│           ├── bug_history.csv
│           ├── module_test_map.csv
│           └── tickets.csv
├── evaluation/                          # Reserved for evaluation scripts and results
├── monitoring/                          # Reserved for monitoring configuration
├── pyproject.toml
├── qa_assistant.code-workspace
├── src/
│   ├── Dockerfile.streamlit
│   ├── adapters/                        # Reserved for external service integrations
│   │   ├── github/
│   │   ├── jira/
│   │   └── slack/
│   ├── agents/                          # Analysis, chat, and test agents
│   │   ├── analyze_agent.py
│   │   ├── chat_agent.py
│   │   ├── explain_agent.py
│   │   └── generate_agent.py
│   ├── api/
│   │   ├── assistant/                   # Assistant API service
│   │   │   ├── Dockerfile.main
│   │   │   ├── main.py
│   │   │   └── requirements.txt
│   │   └── authentification/            # Authentication API service
│   │       ├── Dockerfile.auth
│   │       ├── auth.py
│   │       └── requirements.txt
│   ├── app.py                           # Streamlit entry point
│   ├── core/
│   │   ├── chains.py
│   │   ├── llm.py
│   │   └── schemas.py
│   ├── memory/
│   │   └── memory.py
│   ├── prompts/
│   │   └── prompts.py
│   ├── rag/                             # Reserved for retrieval-augmented generation
│   ├── requirements.txt
│   ├── streamlit_ui/
│   │   ├── __init__.py
│   │   ├── api.py
│   │   ├── auth.py
│   │   ├── chat.py
│   │   ├── features.py
│   │   ├── history.py
│   │   └── render.py
│   └── workflow/                        # Reserved for workflow orchestration
├── tests/
│   ├── conftest.py
│   ├── demo.py
│   ├── test_assistant_api.py
│   ├── test_auth_api.py
│   ├── test_chat_agent.py
│   ├── test_container_integration.py
│   ├── test_full_pipeline.py
│   ├── test_history_timestamps.py
│   ├── test_input_validation.py
│   ├── test_persistence.py
│   ├── test_prompts.py
│   ├── test_schemas.py
│   ├── test_service_auth.py
│   └── test_streamlit_app.py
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
  use `src/app.py` or `tests/test_schemas.py`, not
  `qa_assistant/src/app.py`. Relative paths in a terminal resolve from its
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
   CHAT_MODEL=groq:openai/gpt-oss-120b
   LANGSMITH_TRACING=false
   ```

   Remove or comment out the unused placeholder lines from `.env.example`.
   `CHAT_MODEL` is optional and defaults to the value shown above. To enable
   LangSmith tracing, set `LANGSMITH_TRACING=true` and configure
   `LANGSMITH_API_KEY` and, if needed, `LANGSMITH_ENDPOINT` and
   `LANGSMITH_PROJECT`.

   For an optional **development-only** account, set both `DEV_AUTH_USERNAME`
   and `DEV_AUTH_PASSWORD`. The username must contain 3–20 characters and the
   password at least 8 characters. The account is created only if the username
   does not already exist. Changing or removing these variables does not update
   or delete an existing account.

   `.env` is ignored by Git. Never commit API keys, passwords, or tokens.
   Enabling LangSmith tracing can also send application inputs and outputs to
   LangSmith; consider their sensitivity before enabling it.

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
docker compose up -d --force-recreate auth main streamlit
```

Recreating auth invalidates active tokens; sign in again. Persistent data is
retained in Docker volumes.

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

## Makefile commands

| Command             | Purpose                                                                             |
| ------------------- | ----------------------------------------------------------------------------------- |
| `make build`        | Build service images.                                                               |
| `make up`           | Start the authentication, assistant, and Streamlit services.                        |
| `make down`         | Stop and remove the Compose containers and network; retain volumes.                 |
| `make rebuild`      | Stop, rebuild, and start the services.                                              |
| `make logs`         | Follow service logs.                                                                |
| `make tests`        | Build and run the test suite, then stop the auth and assistant services on success. |
| `make requirements` | Resolve dependencies and regenerate service requirements files.                     |

`make tests` starts the auth and assistant services and stops them after a
successful run, including if they were already running. A failing run may leave
them running.

## Services and endpoints

| Service   | Port | Method and path       | Purpose                                                       |
| --------- | ---- | --------------------- | ------------------------------------------------------------- |
| Streamlit | 8501 | `GET /`               | Web interface.                                                |
| Auth      | 8001 | `POST /signup`        | Register with `username`, `password`, and `password_confirm`. |
| Auth      | 8001 | `POST /login`         | Authenticate and obtain a bearer token.                       |
| Auth      | 8001 | `GET /verify`         | Verify a bearer token.                                        |
| Assistant | 8000 | `POST /analyze`       | Analyze `code`.                                               |
| Assistant | 8000 | `POST /generate_test` | Generate a test for `function`.                               |
| Assistant | 8000 | `POST /explain_test`  | Explain a pytest `test`.                                      |
| Assistant | 8000 | `POST /full_pipeline` | Analyze `code` and, if optimal, generate and explain tests.   |
| Assistant | 8000 | `POST /chat`          | Chat using `message` and a user-specific thread.              |
| Assistant | 8000 | `POST /history`       | Retrieve a user's history by type.                            |

All assistant endpoints require `Authorization: Bearer <access_token>`. For
requests with `session_id`, use the authenticated username; chat requires
`config.configurable.thread_id` to equal `chat:<username>`. Tokens expire after
eight hours.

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

The Streamlit entry point is `src/app.py`; UI modules are in `src/streamlit_ui/`.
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
