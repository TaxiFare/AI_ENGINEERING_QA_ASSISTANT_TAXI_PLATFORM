import streamlit as st

from streamlit_ui.api import api_get


def monitoring_page():
    st.header("Monitoring")
    summary = api_get("/monitoring/summary")
    if not isinstance(summary, dict):
        return
    st.caption(f"Counters of the running API process since {summary['since']}.")
    st.button("Refresh")

    requests_, llm = summary["requests"], summary["llm"]
    with st.container(border=True):
        columns = st.columns(4)
        columns[0].metric("Requests", requests_["total"])
        columns[1].metric("Model calls", llm["calls"])
        columns[2].metric(
            "Tokens (in / out)", f"{llm['input_tokens']} / {llm['output_tokens']}"
        )
        cost = llm["cost_usd"]
        columns[3].metric("Estimated cost", "unknown" if cost is None else f"${cost:.4f}")
        if llm["unpriced_calls"]:
            st.caption(
                f"{llm['unpriced_calls']} model calls have no cost estimate. Set "
                "LLM_INPUT_COST_PER_MTOK and LLM_OUTPUT_COST_PER_MTOK to estimate costs."
            )
        if llm["average_ms"] is not None:
            st.caption(
                f"Average model latency: {llm['average_ms']} ms; errors: {llm['errors']}."
            )

    with st.container(border=True):
        st.subheader("RAG retrieval")
        rag = summary.get("rag")
        if rag is None:
            st.info("RAG metrics are unavailable from the assistant API.")
        else:
            columns = st.columns(5)
            columns[0].metric("Searches", rag["searches"])
            columns[1].metric("Empty searches", rag["empty"])
            columns[2].metric("Lexical fallbacks", rag["fallbacks"])
            columns[3].metric("Search errors", rag["errors"])
            average = rag["average_ms"]
            columns[4].metric("Average search latency", "unknown" if average is None else f"{average} ms")
            st.caption(
                f"{rag['returned_passages']} passages returned before workflow selection and validation. "
                "Counts include individual spec and test searches."
            )
            if rag["by_kind"]:
                st.table(rag["by_kind"])

    with st.container(border=True):
        st.subheader("Requests by route")
        if requests_["routes"]:
            st.table(requests_["routes"])
        else:
            st.info("No requests recorded yet.")

    with st.container(border=True):
        st.subheader("Reviews by status")
        if summary["reviews"]:
            st.table(
                [
                    {"Status": key, "Count": value}
                    for key, value in summary["reviews"].items()
                ]
            )
        else:
            st.info("No reviews processed yet.")
