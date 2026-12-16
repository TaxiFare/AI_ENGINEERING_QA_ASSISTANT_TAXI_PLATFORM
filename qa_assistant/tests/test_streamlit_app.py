import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
import streamlit as st
import streamlit_ace
from streamlit.testing.v1 import AppTest


APP_PATH = str(Path(__file__).resolve().parents[1] / "frontend" / "app.py")


class Response:
    def __init__(self, data, status=200):
        self.data = data
        self.status_code = status
        self.ok = status < 400

    def json(self):
        return self.data


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("DISPLAY_LEGACY_POC_FEATURES", "true")
    def code_editor(*, value, language, tab_size, height, auto_update, key):
        assert language == "python"
        assert tab_size == 4
        assert auto_update
        return st.text_area("Code editor", value=value, height=height, key=key)

    monkeypatch.setattr(streamlit_ace, "st_ace", code_editor)

    def respond(url, json, headers, timeout):
        path = url.split(":8000")[-1].split(":8001")[-1]
        if path == "/signup":
            return Response({"status": "created"})
        if path == "/login":
            return Response(
                {"session_id": json["username"], "access_token": "test-token"}
            )
        assert headers == {"Authorization": "Bearer test-token"}
        responses = {
            "/analyze": {
                "is_optimal": False,
                "issues": "An issue",
                "improvements": "A fix",
            },
            "/generate_test": {"test": '"""python\ndef test_add(): pass\n"""'},
            "/explain_test": {"explanation": "Test explanation"},
            "/full_pipeline": {
                "analysis": {
                    "is_optimal": False,
                    "issues": "An issue",
                    "improvements": "A fix",
                },
                "test": "def test_add(): pass",
                "explanation": "Test explanation",
            },
            "/chat": {"response": {"response": "Hello Alice"}},
            "/history": {"history": []},
        }
        return Response(responses[path])

    mock = Mock(side_effect=respond)
    monkeypatch.setattr(requests, "post", mock)
    monkeypatch.setattr(requests, "get", lambda url, headers, timeout: Response([]))
    return mock


def button(app, label):
    return next(item for item in app.button if item.label == label)


def history_entries(app):
    return [item for item in app.expander if item.label != "Raw"]


def raw_panel(entry):
    return next(item for item in entry.expander if item.label == "Raw")


def login(app):
    app.text_input[0].set_value("alice")
    app.text_input[1].set_value("secure-password")
    button(app, "Sign in").click().run()
    assert not app.exception


@pytest.mark.parametrize(("model", "service", "timeout"), [
    ("local-review", "assistant", 600),
    ("groq-gpt-oss", "assistant", 120),
    ("local-review", "auth", 120),
])
def test_local_model_gets_longer_assistant_timeout(monkeypatch, model, service, timeout):
    from frontend.streamlit_ui import api as client

    monkeypatch.setenv("LITELLM_MODEL", model)
    post = Mock(return_value=Response({}))
    monkeypatch.setattr(requests, "post", post)
    client.api_post(client.API_URL if service == "assistant" else client.AUTH_URL, "/test", {})
    assert post.call_args.kwargs["timeout"] == (5, timeout)


def test_registration_and_login(api):
    app = AppTest.from_file(APP_PATH).run()
    app.text_input(key="signup_username").set_value("alice")
    app.text_input(key="signup_password").set_value("secure-password")
    app.text_input[4].set_value("wrong")
    button(app, "Register").click().run()
    assert "Passwords do not match." in app.error[0].value
    assert api.call_count == 0

    app.text_input[4].set_value("secure-password")
    button(app, "Register").click().run()
    assert app.success
    assert api.call_args.kwargs["json"] == {
        "username": "alice",
        "password": "secure-password",
        "password_confirm": "secure-password",
    }

    login(app)
    assert app.radio[0].value == "Ticket review"
    assert app.session_state["username"] == "alice"
    button(app, "Sign out").click().run()
    assert not app.exception
    assert "token" not in app.session_state


@pytest.mark.parametrize(
    ("page", "endpoint", "field", "editor_key"),
    [
        ("Code analysis", "/analyze", "code", "analysis_code"),
        ("Test generation", "/generate_test", "function", "/generate_test_code"),
        ("Test explanation", "/explain_test", "test", "/explain_test_code"),
        ("Complete pipeline", "/full_pipeline", "code", "/full_pipeline_code"),
    ],
)
def test_feature_forms_send_authenticated_requests(
    api, page, endpoint, field, editor_key
):
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value(page).run()
    code = "def example():\n    return 1"
    app.text_area(key=editor_key).set_value(code)
    button(app, "Submit").click().run()
    assert not app.exception
    call = api.call_args
    assert call.args[0].endswith(endpoint)
    assert call.kwargs["json"] == {field: code, "session_id": "alice"}
    assert call.kwargs["headers"] == {"Authorization": "Bearer test-token"}
    if page == "Test generation":
        assert app.code[0].value == "def test_add(): pass"
    elif page == "Test explanation":
        assert any("Test explanation" in item.value for item in app.markdown)
    elif page == "Complete pipeline":
        assert app.code[0].value == "def test_add(): pass"
    else:
        assert app.warning


@pytest.mark.parametrize(
    ("page", "editor_key"),
    [
        ("Code analysis", "analysis_code"),
        ("Test generation", "/generate_test_code"),
        ("Test explanation", "/explain_test_code"),
        ("Complete pipeline", "/full_pipeline_code"),
    ],
)
def test_feature_input_persists_until_cleared(api, page, editor_key):
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value(page).run()
    submitted_code = "def example():\n    return 1"
    app.text_area(key=editor_key).set_value(submitted_code)
    button(app, "Submit").click().run()

    app.radio[0].set_value("Chat").run()
    app.radio[0].set_value(page).run()
    assert app.text_area[0].value == submitted_code
    assert app.session_state["results"]

    unsent_code = "def example():\n    return 2"
    app.text_area[0].set_value(unsent_code).run()
    app.radio[0].set_value("History").run()
    app.radio[0].set_value(page).run()
    assert app.text_area[0].value == unsent_code

    calls = api.call_count
    button(app, "Clear").click().run()
    assert app.text_area[0].value == ""
    assert api.call_count == calls
    assert app.session_state["results"]

    app.radio[0].set_value("History").run()
    app.radio[0].set_value(page).run()
    assert app.text_area[0].value == ""


def test_feature_inputs_are_independent(api):
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Code analysis").run()
    app.text_area(key="analysis_code").set_value("analysis input").run()
    app.radio[0].set_value("Test generation").run()
    app.text_area(key="/generate_test_code").set_value("generation input").run()
    button(app, "Clear").click().run()

    app.radio[0].set_value("Code analysis").run()
    assert app.text_area[0].value == "analysis input"
    app.radio[0].set_value("Test generation").run()
    assert app.text_area[0].value == ""


@pytest.mark.parametrize(
    ("page", "endpoint", "editor_key"),
    [
        ("Test generation", "/generate_test", "/generate_test_code"),
        ("Complete pipeline", "/full_pipeline", "/full_pipeline_code"),
    ],
)
@pytest.mark.parametrize("encoding", ["json", "line_breaks"])
@pytest.mark.parametrize("wrapper", ["none", "triple"])
def test_generated_test_displays_escaped_line_breaks(
    api, page, endpoint, editor_key, encoding, wrapper
):
    respond = api.side_effect
    code = (
        "import pytest\n# Adjust the import for where it's defined.\n\n"
        '@pytest.mark.parametrize("a,b,expected", [(1, 2, 3)])\n'
        "def test_add(a, b, expected):\n"
        '    assert add("foo", "bar") == "foobar"\n'
        '    assert newline() == "\\n"\n'
    )
    wrapped = f'"""python\n{code}"""' if wrapper == "triple" else code
    escaped = (
        json.dumps(wrapped)[1:-1]
        if encoding == "json"
        else wrapped.replace("\n", "\\n")
    )

    def escaped_result(url, json, headers, timeout):
        if url.endswith(endpoint):
            if endpoint == "/generate_test":
                return Response({"test": escaped})
            return Response(
                {
                    "analysis": {
                        "is_optimal": True,
                        "issues": "none",
                        "improvements": "none",
                    },
                    "test": escaped,
                    "explanation": "Explanation",
                }
            )
        return respond(url, json, headers, timeout)

    api.side_effect = escaped_result
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value(page).run()
    app.text_area(key=editor_key).set_value("def add(a, b): return a + b")
    button(app, "Submit").click().run()

    assert not app.exception
    assert app.code[0].value == code.rstrip("\n")


def test_generated_test_preserves_python_string_escapes(api):
    respond = api.side_effect
    code = r'assert newline() == "\n"'

    def test_result(url, json, headers, timeout):
        if url.endswith("/generate_test"):
            return Response({"test": code})
        return respond(url, json, headers, timeout)

    api.side_effect = test_result
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Test generation").run()
    app.text_area(key="/generate_test_code").set_value("def newline(): return ''")
    button(app, "Submit").click().run()

    assert not app.exception
    assert app.code[0].value == code


def test_generated_test_preserves_string_escapes_with_escaped_line_breaks(api):
    respond = api.side_effect
    code = "def test_newline():\n    assert newline() == '\\n'"

    def test_result(url, json, headers, timeout):
        if url.endswith("/generate_test"):
            return Response({"test": code.replace("\n", "\\n")})
        return respond(url, json, headers, timeout)

    api.side_effect = test_result
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Test generation").run()
    app.text_area(key="/generate_test_code").set_value("def newline(): return ''")
    button(app, "Submit").click().run()

    assert not app.exception
    assert app.code[0].value == code


def test_generated_test_displays_mixed_line_breaks(api):
    respond = api.side_effect
    code = (
        "import pytest\n\n"
        "# Import the function from its module\n"
        "from my_module import add\n\n"
        '@pytest.mark.parametrize("a,b,expected", [(1, 2, 3)])\n'
        "def test_add(a, b, expected):\n"
        '    """Check that add returns the expected value."""\n'
        '    assert add(a, b) == expected, "\\n"\n'
    )
    mixed = "# Generated tests\n" + code.replace("\n", "\\n", 5)
    code = "# Generated tests\n" + code

    def test_result(url, json, headers, timeout):
        if url.endswith("/generate_test"):
            return Response({"test": mixed})
        return respond(url, json, headers, timeout)

    api.side_effect = test_result
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Test generation").run()
    app.text_area(key="/generate_test_code").set_value("def add(a, b): return a + b")
    button(app, "Submit").click().run()

    assert not app.exception
    assert app.code[0].value == code.rstrip("\n")


def test_generated_test_displays_mixed_line_breaks_with_comments(api):
    respond = api.side_effect
    mixed = (
        r"import pytest\n\n"
        r"# Adjust the import according to the actual module name where `add` is defined\n"
        "# For example, if the function is in a file named `my_module.py`, use:\n"
        r"# from my_module import add\n\n"
        r"# Here we assume it is available in the current namespace for illustration purposes\n"
        r"from my_module import add\n\n\n"
        r"def test_add_integers():\n"
        r"    assert add(2, 3) == 5\n"
        r"    assert add(-1, 4) == 3\n\n"
        r"def test_add_floats():\n"
        r"    assert add(2.5, 3.1) == pytest.approx(5.6)\n"
        r"    assert add(-0.5, 0.2) == pytest.approx(-0.3)\n\n"
        r"def test_add_zero():\n"
        r"    assert add(0, 0) == 0\n"
        r"    assert add(0, 5) == 5\n"
        r"    assert add(5, 0) == 5\n\n"
        r"def test_add_mixed_types_raises():\n"
        r"    with pytest.raises(TypeError):\n"
        r'        add(1, "a")\n'
        r"    with pytest.raises(TypeError):\n"
        r"        add([1], 2)"
    )
    expected = mixed.replace("\\n", "\n")

    def test_result(url, json, headers, timeout):
        if url.endswith("/generate_test"):
            return Response({"test": mixed})
        return respond(url, json, headers, timeout)

    api.side_effect = test_result
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Test generation").run()
    app.text_area(key="/generate_test_code").set_value("def add(a, b): return a + b")
    button(app, "Submit").click().run()

    assert not app.exception
    assert app.code[0].value == expected


@pytest.mark.parametrize("encoding", ["json", "line_breaks", "mixed"])
@pytest.mark.parametrize("page", ["Test explanation", "Complete pipeline", "History"])
def test_explanation_displays_escaped_markdown(api, page, encoding):
    respond = api.side_effect
    explanation = (
        "It's a test of the `\\n` character.\n\n"
        "### Function under test\n"
        "```python\n"
        "def test_newline():\n"
        '    assert newline() == "\\n"\n'
        "```\n\n"
        'The test checks "newline" values.'
    )
    if encoding == "json":
        escaped = json.dumps(explanation)[1:-1]
    elif encoding == "line_breaks":
        escaped = explanation.replace("\n", "\\n")
    else:
        escaped = explanation.replace("\n", "\\n", 4)

    def test_result(url, json, headers, timeout):
        if url.endswith("/explain_test"):
            return Response({"explanation": escaped})
        if url.endswith("/full_pipeline"):
            return Response(
                {
                    "analysis": {
                        "is_optimal": True,
                        "issues": "none",
                        "improvements": "none",
                    },
                    "explanation": escaped,
                }
            )
        if url.endswith("/history"):
            return Response(
                {"history": [{"type": "ai", "content": serialized_result}]}
            )
        return respond(url, json, headers, timeout)

    serialized_result = json.dumps({"explanation": escaped})
    api.side_effect = test_result
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value(page).run()
    if page == "History":
        app.selectbox[0].set_value("Test explanation").run()
        button(app, "Show history").click().run()
    else:
        editor_key = (
            "/explain_test_code" if page == "Test explanation" else "/full_pipeline_code"
        )
        app.text_area(key=editor_key).set_value("def test_example(): pass")
        button(app, "Submit").click().run()

    assert not app.exception
    assert any(item.value == explanation for item in app.markdown)


@pytest.mark.parametrize(
    ("explanation", "expected"),
    [
        (
            r"### Function\n`python\ndef add(a, b):\n    return a + b\n`",
            "### Function\n```python\ndef add(a, b):\n    return a + b\n```",
        ),
        (
            "### Function\n```python\n# A literal \\n sequence\nassert True\n```",
            "### Function\n```python\n# A literal \\n sequence\nassert True\n```",
        ),
    ],
)
def test_explanation_code_blocks(api, explanation, expected):
    respond = api.side_effect

    def test_result(url, json, headers, timeout):
        if url.endswith("/explain_test"):
            return Response({"explanation": explanation})
        return respond(url, json, headers, timeout)

    api.side_effect = test_result
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Test explanation").run()
    app.text_area(key="/explain_test_code").set_value("def test_example(): pass")
    button(app, "Submit").click().run()

    assert not app.exception
    assert any(item.value == expected for item in app.markdown)


@pytest.mark.parametrize("encoding", ["json", "line_breaks"])
def test_history_formats_escaped_test_code(api, encoding):
    respond = api.side_effect
    code = 'def test_add():\n    assert add("a", "b") == "ab"'
    wrapped = f"```python\n{code}\n```"
    escaped = (
        json.dumps(wrapped)[1:-1]
        if encoding == "json"
        else wrapped.replace("\n", "\\n")
    )

    def history_response(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response(
                {
                    "history": [
                        {
                            "type": "human",
                            "content": "Function:\ndef add(a, b): return a + b",
                        },
                        {"type": "ai", "content": serialized_result},
                    ]
                }
            )
        return respond(url, json, headers, timeout)

    serialized_result = json.dumps({"test": escaped})
    api.side_effect = history_response
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value("Test generation").run()
    button(app, "Show history").click().run()

    assert not app.exception
    assert app.code[1].value == code


def test_chat_and_history_use_correct_session(api):
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Chat").run()
    assert api.call_args.kwargs["json"] == {
        "history_type": "chat",
        "session_id": "alice",
    }
    app.chat_input[0].set_value("Merhaba").run()
    assert not app.exception
    assert api.call_args.kwargs["json"] == {
        "message": "Merhaba",
        "config": {"configurable": {"thread_id": "chat:alice"}},
    }
    assert any("Hello Alice" in item.value for item in app.markdown)

    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value("Pipeline").run()
    button(app, "Show history").click().run()
    assert api.call_args.kwargs["json"] == {
        "history_type": "pipeline",
        "session_id": "alice",
    }
    assert app.info[0].value == "No history has been recorded yet."


@pytest.mark.parametrize(
    "history_type", ["Code analysis", "Test generation", "Test explanation", "Chat"]
)
def test_history_groups_each_request_with_its_response(api, history_type):
    respond = api.side_effect

    def history_response(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response(
                {
                    "history": [
                        {"type": "human", "content": "first request"},
                        {"type": "ai", "content": "first response"},
                        {"type": "human", "content": "second request"},
                        {"type": "ai", "content": "second response"},
                        {"type": "human", "content": "unanswered request"},
                    ]
                }
            )
        return respond(url, json, headers, timeout)

    api.side_effect = history_response
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value(history_type).run()
    button(app, "Show history").click().run()

    assert not app.exception
    entries = history_entries(app)
    assert len(entries) == 3
    assert [item.value for item in entries[0].markdown] == ["unanswered request"]
    assert [item.value for item in entries[1].markdown] == [
        "second request",
        "second response",
    ]
    assert [item.value for item in entries[2].markdown] == [
        "first request",
        "first response",
    ]
    raw = raw_panel(entries[2])
    assert raw.label == "Raw"
    assert [item.value for item in raw.caption] == ["human", "ai"]
    assert [json.loads(item.value) for item in raw.get("json")] == [
        {"content": "first request"},
        {"content": "first response"},
    ]
    assert [json.loads(item.value) for item in raw_panel(entries[0]).get("json")] == [
        {"content": "unanswered request"}
    ]


def test_pipeline_history_keeps_each_record_in_one_entry(api):
    respond = api.side_effect

    def history_response(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response(
                {
                    "history": [
                        {
                            "code": "x = 1",
                            "result": {
                                "is_optimal": True,
                                "issues": "none",
                                "improvements": "none",
                            },
                        },
                        {
                            "code": "x = 2",
                            "result": {
                                "is_optimal": False,
                                "issues": "issue",
                                "improvements": "fix",
                            },
                        },
                    ]
                }
            )
        return respond(url, json, headers, timeout)

    api.side_effect = history_response
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value("Pipeline").run()
    button(app, "Show history").click().run()

    assert not app.exception
    entries = history_entries(app)
    assert len(entries) == 2
    assert [item.value for item in app.code] == ["x = 2", "x = 1"]
    assert [item.value for item in entries[0].caption][:2] == ["human", "ai"]
    assert entries[0].warning
    assert entries[1].success
    raw = raw_panel(entries[1])
    assert [item.value for item in raw.caption] == ["human", "ai"]
    assert [json.loads(item.value) for item in raw.get("json")] == [
        {"code": "x = 1"},
        {"result": {"is_optimal": True, "issues": "none", "improvements": "none"}},
    ]


@pytest.mark.parametrize("history_type", ["Code analysis", "Pipeline"])
def test_history_displays_timestamp_without_changing_raw_content(api, history_type):
    respond = api.side_effect
    timestamp = "2026-11-30T03:12:34+00:00"
    result = {"is_optimal": True, "issues": "none", "improvements": "none"}
    content = json.dumps(result)
    if history_type == "Pipeline":
        history = [{"code": "x = 1", "result": result, "timestamp": timestamp}]
        expected_raw = [{"code": "x = 1"}, {"result": result}]
    else:
        history = [
            {"type": "human", "content": "Code:\nx = 1", "timestamp": timestamp},
            {"type": "ai", "content": content},
        ]
        expected_raw = [{"content": "Code:\nx = 1"}, {"content": content}]

    def history_response(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response({"history": history})
        return respond(url, json, headers, timeout)

    api.side_effect = history_response
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value(history_type).run()
    button(app, "Show history").click().run()

    assert not app.exception
    entry = history_entries(app)[0]
    assert entry.label == timestamp
    assert [
        json.loads(item.value) for item in raw_panel(entry).get("json")
    ] == expected_raw


@pytest.mark.parametrize("history_type", ["Code analysis", "Pipeline"])
def test_history_sorts_entries_by_timestamp_newest_first(api, history_type):
    respond = api.side_effect
    older = "2026-11-30T06:00:00+03:00"
    newer = "2026-11-30T03:30:00+00:00"
    result = {"is_optimal": True, "issues": "none", "improvements": "none"}
    if history_type == "Pipeline":
        history = [
            {"code": "new", "result": result, "timestamp": newer},
            {"code": "legacy", "result": result},
            {"code": "old", "result": result, "timestamp": older},
            {"code": "invalid", "result": result, "timestamp": "not-a-date"},
        ]
    else:
        history = [
            {"type": "human", "content": "Code:\nnew", "timestamp": newer},
            {"type": "ai", "content": json.dumps(result)},
            {"type": "human", "content": "Code:\nlegacy"},
            {"type": "ai", "content": json.dumps(result)},
            {"type": "human", "content": "Code:\nold", "timestamp": older},
            {"type": "ai", "content": json.dumps(result)},
            {"type": "human", "content": "Code:\ninvalid", "timestamp": "not-a-date"},
            {"type": "ai", "content": json.dumps(result)},
        ]

    def history_response(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response({"history": history})
        return respond(url, json, headers, timeout)

    api.side_effect = history_response
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value(history_type).run()
    button(app, "Show history").click().run()

    assert not app.exception
    entries = history_entries(app)
    assert [entry.label for entry in entries] == [
        newer, older, "Invalid timestamp", "Timestamp unavailable"
    ]
    assert [entry.code[0].value for entry in entries] == [
        "new", "old", "invalid", "legacy"
    ]
    assert all(
        [caption.value for caption in entry.caption][:2] == ["human", "ai"]
        for entry in entries
    )


def test_pipeline_history_formats_complete_result(api):
    respond = api.side_effect
    code = "def add(a, b):\n    return a + b"
    test_code = "def test_add():\n    assert add(1, 2) == 3"
    result = {
        "analysis": {"is_optimal": True, "issues": "none", "improvements": "Add hints"},
        "test": json.dumps(test_code)[1:-1],
        "explanation": "## Explanation\nChecks addition.",
    }

    def history_response(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response({"history": [{"code": code, "result": result}]})
        return respond(url, json, headers, timeout)

    api.side_effect = history_response
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value("Pipeline").run()
    button(app, "Show history").click().run()

    assert not app.exception
    entry = history_entries(app)[0]
    assert [item.value for item in entry.caption][:2] == ["human", "ai"]
    assert [item.value for item in entry.code] == [code, test_code]
    assert entry.success
    assert any(item.value == "Add hints" for item in entry.markdown)
    assert any(item.value == result["explanation"] for item in entry.markdown)
    raw = raw_panel(entry)
    assert [item.value for item in raw.caption] == ["human", "ai"]
    assert [json.loads(item.value) for item in raw.get("json")] == [
        {"code": code},
        {"result": result},
    ]


@pytest.mark.parametrize(
    ("record", "error"),
    [
        (
            {
                "code": 123,
                "result": {
                    "is_optimal": True,
                    "issues": "none",
                    "improvements": "none",
                },
            },
            "The pipeline input has an unexpected format.",
        ),
        (
            {"code": "x = 1", "result": "invalid"},
            "The pipeline response has an unexpected format.",
        ),
    ],
)
def test_pipeline_history_reports_invalid_records(api, record, error):
    respond = api.side_effect

    def history_response(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response({"history": [record]})
        return respond(url, json, headers, timeout)

    api.side_effect = history_response
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value("Pipeline").run()
    button(app, "Show history").click().run()

    assert not app.exception
    assert app.error[0].value == error
    raw = raw_panel(history_entries(app)[0])
    assert [json.loads(item.value) for item in raw.get("json")] == [
        {"code": record["code"]},
        {"result": record["result"]},
    ]


@pytest.mark.parametrize(
    ("history_type", "prefix", "result"),
    [
        (
            "Code analysis",
            "Code:\n",
            {"is_optimal": False, "issues": "An issue", "improvements": "A fix"},
        ),
        (
            "Test generation",
            "Function:\n",
            {"test": '"""python\ndef test_add(): pass\n"""'},
        ),
        (
            "Test explanation",
            "Test:\n",
            {"explanation": "## Explanation\nThe test checks addition."},
        ),
    ],
)
def test_history_formats_structured_results(api, history_type, prefix, result):
    respond = api.side_effect
    code = "def add(a, b):\n    return a + b"

    def history_response(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response(
                {
                    "history": [
                        {"type": "human", "content": prefix + code},
                        {"type": "ai", "content": serialized_result},
                    ]
                }
            )
        return respond(url, json, headers, timeout)

    serialized_result = json.dumps(result)
    api.side_effect = history_response
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value(history_type).run()
    button(app, "Show history").click().run()

    assert not app.exception
    entries = history_entries(app)
    assert len(entries) == 1
    assert entries[0].code[0].value == code
    raw_messages = raw_panel(entries[0]).get("json")
    assert json.loads(raw_messages[0].value) == {"content": prefix + code}
    assert json.loads(raw_messages[1].value) == {"content": serialized_result}
    if history_type == "Code analysis":
        assert app.warning
        assert [item.value for item in app.subheader] == [
            "Identified issues",
            "Suggested improvements",
        ]
        assert any(item.value == "An issue" for item in app.markdown)
        assert any(item.value == "A fix" for item in app.markdown)
    elif history_type == "Test generation":
        assert app.code[1].value == "def test_add(): pass"
    else:
        assert any(item.value == result["explanation"] for item in app.markdown)


def test_history_reports_invalid_structured_result(api):
    respond = api.side_effect

    def history_response(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response({"history": [{"type": "ai", "content": '{"test": 123}'}]})
        return respond(url, json, headers, timeout)

    api.side_effect = history_response
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("History").run()
    app.selectbox[0].set_value("Test generation").run()
    button(app, "Show history").click().run()

    assert not app.exception
    assert app.error[0].value == "The test response has an unexpected format."


def test_service_errors_and_expired_token_are_visible(api):
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Code analysis").run()
    api.side_effect = requests.ConnectionError("unavailable")
    app.text_area[0].set_value("x = 1")
    button(app, "Submit").click().run()
    assert "Could not reach the service" in app.error[0].value
    assert not app.exception

    api.side_effect = None
    api.return_value = Response({"detail": "Invalid token"}, 401)
    app.text_area[0].set_value("x = 1")
    button(app, "Submit").click().run()
    assert not app.exception
    assert "Your session" in app.warning[0].value
    assert "token" not in app.session_state


def test_invalid_test_generation_input_shows_api_error(api):
    respond = api.side_effect

    def reject_invalid_function(url, json, headers, timeout):
        if url.endswith("/generate_test"):
            return Response(
                {"detail": "Enter a Python function to generate a test."}, 422
            )
        return respond(url, json, headers, timeout)

    api.side_effect = reject_invalid_function
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Test generation").run()
    app.text_area(key="/generate_test_code").set_value("dfgfdgfd")
    button(app, "Submit").click().run()

    assert not app.exception
    assert (
        app.error[0].value == "Enter a Python function to generate a test. (HTTP 422)"
    )
    assert not app.code


def test_pipeline_displays_analysis_when_pipeline_stops_early(api):
    respond = api.side_effect

    def early_result(url, json, headers, timeout):
        if url.endswith("/full_pipeline"):
            return Response(
                {"is_optimal": True, "issues": "None", "improvements": "None"}
            )
        return respond(url, json, headers, timeout)

    api.side_effect = early_result
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Complete pipeline").run()
    app.text_area[0].set_value("x = 1")
    button(app, "Submit").click().run()
    assert not app.exception
    assert app.success
    assert not app.code


def test_chat_loads_existing_history(api):
    respond = api.side_effect

    def existing_history(url, json, headers, timeout):
        if url.endswith("/history"):
            return Response(
                {
                    "history": [
                        {"type": "human", "content": "My name is Alice"},
                        {"type": "ai", "content": '{"response": "Hello Alice"}'},
                    ]
                }
            )
        return respond(url, json, headers, timeout)

    api.side_effect = existing_history
    app = AppTest.from_file(APP_PATH).run()
    login(app)
    app.radio[0].set_value("Chat").run()
    assert not app.exception
    assert len(app.chat_message) == 2
    assert any("Hello Alice" in item.value for item in app.markdown)
