import streamlit as st

from streamlit_ui.api import API_URL, api_post, history_request
from streamlit_ui.render import message_content


def chat_page():
    st.header("Chat")
    if "chat_messages" not in st.session_state:
        history = history_request("chat")
        if history is None:
            return
        st.session_state.chat_messages = [
            {
                "role": item["type"],
                "content": message_content(item["content"]),
            }
            for item in history
            if isinstance(item, dict)
            and item.get("type") in ("human", "ai")
            and isinstance(item.get("content"), str)
        ]

    for message in st.session_state.chat_messages:
        with st.chat_message(message["role"]):
            st.write(message["content"])

    prompt = st.chat_input("Type your message")
    if prompt:
        with st.chat_message("user"):
            st.write(prompt)
        with st.spinner("Preparing a response..."):
            result = api_post(
                API_URL,
                "/chat",
                {
                    "message": prompt,
                    "config": {
                        "configurable": {
                            "thread_id": f"chat:{st.session_state.username}"
                        }
                    },
                },
                authenticated=True,
            )
        if result is not None:
            response = result.get("response")
            if not isinstance(response, dict) or not isinstance(
                response.get("response"), str
            ):
                st.error("The chat response has an unexpected format.")
                return
            st.session_state.chat_messages.extend(
                [
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": response["response"]},
                ]
            )
            with st.chat_message("assistant"):
                st.write(response["response"])
