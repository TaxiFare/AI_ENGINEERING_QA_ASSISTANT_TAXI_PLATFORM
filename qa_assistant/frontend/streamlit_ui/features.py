import streamlit as st
import streamlit_ace

from streamlit_ui.api import API_URL, api_post
from streamlit_ui.render import display_result


def clear_input(endpoint: str):
    st.session_state.feature_inputs[endpoint] = ""
    versions = st.session_state.editor_versions
    versions[endpoint] = versions.get(endpoint, 0) + 1


def feature_page(title: str, endpoint: str, field: str, label: str):
    st.header(title)
    inputs = st.session_state.setdefault("feature_inputs", {})
    versions = st.session_state.setdefault("editor_versions", {})
    editor_key = "analysis_code" if endpoint == "/analyze" else f"{endpoint}_code"
    if versions.get(endpoint, 0):
        editor_key = f"{editor_key}_{versions[endpoint]}"
    st.markdown(label)
    text = streamlit_ace.st_ace(
        value=inputs.get(endpoint, ""),
        language="python",
        tab_size=4,
        height=220,
        auto_update=True,
        key=editor_key,
    )
    inputs[endpoint] = text
    submit_column, clear_column, _ = st.columns([1, 1, 8])
    with submit_column:
        submitted = st.button("Submit", type="primary")
    with clear_column:
        st.button("Clear", on_click=clear_input, args=(endpoint,))
    if submitted:
        st.session_state.results.pop(endpoint, None)
        if not text.strip():
            st.error("Enter some content to continue.")
        else:
            with st.spinner("Processing..."):
                result = api_post(
                    API_URL,
                    endpoint,
                    {field: text, "session_id": st.session_state.username},
                    authenticated=True,
                )
            if result is not None:
                st.session_state.results[endpoint] = result

    result = st.session_state.results.get(endpoint)
    if result is None:
        return
    st.divider()
    display_result(endpoint, result)
