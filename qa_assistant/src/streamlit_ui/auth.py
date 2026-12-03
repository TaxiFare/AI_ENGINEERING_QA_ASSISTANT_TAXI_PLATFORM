import streamlit as st

from streamlit_ui.api import AUTH_URL, api_post


def landing_page():
    st.title("🐍 Python Test Assistant")
    st.write("Analyze your code, generate tests, and explore the results.")
    notice = st.session_state.pop("notice", None)
    if notice:
        st.warning(notice)

    login_tab, signup_tab = st.tabs(["Sign in", "Register"])
    with login_tab:
        with st.form("login"):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in", type="primary")
        if submitted:
            if not username.strip() or not password:
                st.error("Username and password are required.")
            else:
                data = api_post(
                    AUTH_URL,
                    "/login",
                    {"username": username.strip(), "password": password},
                )
                if data is not None:
                    token, session_id = data.get("access_token"), data.get("session_id")
                    if (
                        not isinstance(token, str)
                        or not token
                        or not isinstance(session_id, str)
                        or not session_id
                    ):
                        st.error("The login response has an unexpected format.")
                    else:
                        st.session_state.token = token
                        st.session_state.username = session_id
                        st.session_state.results = {}
                        st.rerun()

    with signup_tab:
        with st.form("signup"):
            username = st.text_input("Username", key="signup_username")
            password = st.text_input("Password", type="password", key="signup_password")
            confirmation = st.text_input("Confirm password", type="password")
            submitted = st.form_submit_button("Register")
        if submitted:
            if not username.strip() or not password or not confirmation:
                st.error("Please complete all registration fields.")
            elif password != confirmation:
                st.error("Passwords do not match.")
            else:
                data = api_post(
                    AUTH_URL,
                    "/signup",
                    {
                        "username": username.strip(),
                        "password": password,
                        "password_confirm": confirmation,
                    },
                )
                if data is not None:
                    st.success("Your account has been created. You can now sign in.")
