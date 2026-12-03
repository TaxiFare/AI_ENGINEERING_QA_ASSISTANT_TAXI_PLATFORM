import os

import requests
import streamlit as st

AUTH_URL = os.getenv("AUTH_URL", "http://localhost:8001").rstrip("/")
API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")


def api_post(base_url: str, endpoint: str, payload: dict, authenticated: bool = False):
    headers = {}
    if authenticated:
        headers["Authorization"] = f"Bearer {st.session_state.token}"
    try:
        response = requests.post(
            f"{base_url}{endpoint}",
            json=payload,
            headers=headers,
            timeout=(5, 120),
        )
    except requests.RequestException:
        st.error("Could not reach the service. Make sure the services are running.")
        return None

    if authenticated and response.status_code == 401:
        st.session_state.clear()
        st.session_state.notice = (
            "Your session is invalid or has expired. Please sign in again."
        )
        st.rerun()

    try:
        data = response.json()
    except ValueError:
        st.error(
            f"The service returned an invalid response (HTTP {response.status_code})."
        )
        return None

    if not response.ok:
        detail = data.get("detail") if isinstance(data, dict) else None
        if isinstance(detail, list):
            detail = "; ".join(
                item.get("msg", "Invalid data")
                for item in detail
                if isinstance(item, dict)
            )
        if not isinstance(detail, str) or not detail:
            detail = "The request could not be completed."
        st.error(f"{detail} (HTTP {response.status_code})")
        return None
    if not isinstance(data, dict):
        st.error("The service returned an unexpected response.")
        return None
    return data


def history_request(history_type: str):
    data = api_post(
        API_URL,
        "/history",
        {"history_type": history_type, "session_id": st.session_state.username},
        authenticated=True,
    )
    if data is None:
        return None
    if not isinstance(data.get("history"), list):
        st.error("The history response has an unexpected format.")
        return None
    return data["history"]
