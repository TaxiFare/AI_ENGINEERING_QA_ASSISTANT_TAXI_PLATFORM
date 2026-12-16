import os

import streamlit as st

from streamlit_ui.auth import landing_page
from streamlit_ui.chat import chat_page
from streamlit_ui.features import feature_page
from streamlit_ui.history import history_page
from streamlit_ui.monitoring import monitoring_page
from streamlit_ui.reviews import review_page

st.set_page_config(page_title="Python Test Assistant", page_icon="🐍", layout="wide")


def main():
    if not st.session_state.get("token"):
        landing_page()
        return

    legacy_features = os.getenv("DISPLAY_LEGACY_POC_FEATURES", "false").strip().lower()
    if legacy_features not in {"true", "false"}:
        st.error("DISPLAY_LEGACY_POC_FEATURES must be true or false.")
        return

    features = ["Ticket review"]
    if legacy_features == "true":
        features.extend([
            "Code analysis",
            "Test generation",
            "Test explanation",
            "Complete pipeline",
        ])
    features.extend(["Monitoring", "History", "Chat"])

    with st.sidebar:
        st.title("🐍 Test Assistant")
        st.caption(f"User: {st.session_state.username}")
        page = st.radio("Features", features)
        if st.button("Sign out"):
            st.session_state.clear()
            st.rerun()

    if page == "Code analysis":
        feature_page(page, "/analyze", "code", "Python code to analyze")
    elif page == "Test generation":
        feature_page(page, "/generate_test", "function", "Python function to test")
    elif page == "Test explanation":
        feature_page(page, "/explain_test", "test", "Pytest test to explain")
    elif page == "Complete pipeline":
        feature_page(page, "/full_pipeline", "code", "Python code to process")
    elif page == "Chat":
        chat_page()
    elif page == "Ticket review":
        review_page()
    elif page == "Monitoring":
        monitoring_page()
    else:
        history_page()


main()
