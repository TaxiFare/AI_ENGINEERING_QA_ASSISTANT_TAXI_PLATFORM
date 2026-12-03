import json
from datetime import datetime, timezone

import streamlit as st

from streamlit_ui.api import history_request
from streamlit_ui.render import display_result, message_content

HISTORY_TYPES = {
    "Code analysis": "analyze",
    "Test generation": "generate",
    "Test explanation": "explain",
    "Pipeline": "pipeline",
    "Chat": "chat",
}

ENDPOINTS = {
    "analyze": "/analyze",
    "generate": "/generate_test",
    "explain": "/explain_test",
}
PREFIXES = {
    "analyze": "Code:\n",
    "generate": "Function:\n",
    "explain": "Test:\n",
}


def group_history(history: list) -> list:
    entries = []
    for item in history:
        if (
            isinstance(item, dict)
            and item.get("type") == "ai"
            and entries
            and len(entries[-1]) == 1
            and isinstance(entries[-1][0], dict)
            and entries[-1][0].get("type") == "human"
        ):
            entries[-1].append(item)
        else:
            entries.append([item])
    return entries


def entry_timestamp(entry: list) -> datetime | None:
    if not isinstance(entry[0], dict):
        return None
    timestamp = entry[0].get("timestamp")
    if not isinstance(timestamp, str):
        return None
    try:
        parsed = datetime.fromisoformat(timestamp)
    except ValueError:
        return None
    if parsed.utcoffset() is None:
        return None
    return parsed


def display_history_item(item, history_type: str):
    if isinstance(item, dict) and "code" in item and "result" in item:
        st.caption("human")
        if isinstance(item["code"], str):
            st.code(item["code"], language="python")
        else:
            st.error("The pipeline input has an unexpected format.")
        st.caption("ai")
        if isinstance(item["result"], dict):
            display_result("/full_pipeline", item["result"])
        else:
            st.error("The pipeline response has an unexpected format.")
    elif isinstance(item, dict):
        st.caption(item.get("type"))
        content = item.get("content", "")
        prefix = PREFIXES.get(history_type)
        if (
            item.get("type") == "human"
            and isinstance(content, str)
            and prefix is not None
            and content.startswith(prefix)
        ):
            st.code(content[len(prefix) :], language="python")
        elif (
            item.get("type") == "ai"
            and history_type in ENDPOINTS
            and isinstance(content, str)
        ):
            try:
                result = json.loads(content)
            except json.JSONDecodeError:
                result = None
            if isinstance(result, dict):
                display_result(ENDPOINTS[history_type], result)
            else:
                st.write(content)
        else:
            st.write(message_content(content))
    else:
        st.write(item)


def display_raw_entry(entry: list):
    with st.expander("Raw"):
        for item in entry:
            if isinstance(item, dict) and "code" in item and "result" in item:
                st.caption("human")
                st.json({"code": item["code"]})
                st.caption("ai")
                st.json(
                    {
                        key: value
                        for key, value in item.items()
                        if key not in ("code", "timestamp")
                    }
                )
            elif isinstance(item, dict) and item.get("type") in ("human", "ai"):
                st.caption(item["type"])
                raw_item = {
                    key: value
                    for key, value in item.items()
                    if key not in ("type", "timestamp")
                }
                st.json(json.dumps(raw_item, ensure_ascii=False))
            else:
                st.json(json.dumps(item, ensure_ascii=False))


def history_page():
    st.header("History")
    choice = st.selectbox("History type", list(HISTORY_TYPES))
    if st.button("Show history", type="primary"):
        st.session_state.pop("history_result", None)
        history = history_request(HISTORY_TYPES[choice])
        if history is not None:
            st.session_state.history_result = (HISTORY_TYPES[choice], history)

    saved = st.session_state.get("history_result")
    if not saved or saved[0] != HISTORY_TYPES[choice]:
        return
    history = saved[1]
    if not history:
        st.info("No history has been recorded yet.")
        return

    entries = reversed(group_history(history))
    for entry in sorted(
        entries,
        key=lambda item: entry_timestamp(item) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    ):
        timestamp = entry_timestamp(entry)
        if timestamp is not None:
            label = entry[0]["timestamp"]
        elif isinstance(entry[0], dict) and "timestamp" in entry[0]:
            label = "Invalid timestamp"
        else:
            label = "Timestamp unavailable"
        with st.expander(label):
            for item in entry:
                display_history_item(item, HISTORY_TYPES[choice])
            display_raw_entry(entry)
