import uuid

import streamlit as st

from streamlit_ui.api import API_URL, api_get, api_post


def review_page():
    st.header("Ticket review")
    st.caption(
        "Simulated tracker: tickets come from the catalogue files. "
        "Model assessments, when enabled, require human review."
    )

    tickets = api_get("/tickets")
    if not isinstance(tickets, list):
        return
    with st.expander("Tickets in the catalogue"):
        st.table(
            [
                {"Ticket": item["id"], "Title": item["title"], "Status": item["status"]}
                for item in tickets
            ]
        )

    with st.expander("Recent reviews"):
        recent = api_get("/reviews")
        if isinstance(recent, list):
            labels = {
                item["id"]: f"{item['ticket_id']} · {item['status']} · {item['created_at']}"
                for item in recent
            }
            selected = st.selectbox(
                "Review", options=list(labels), index=None, format_func=labels.get,
                placeholder="Select a review",
            )
            if st.button("Load review", disabled=selected is None):
                loaded = api_get(f"/reviews/{selected}")
                if isinstance(loaded, dict):
                    st.session_state.review = loaded
                    st.rerun()
                elif loaded is not None:
                    st.error("The review response has an unexpected format.")
        elif recent is not None:
            st.error("The reviews response has an unexpected format.")

    ticket_id = st.text_input("Ticket id", value="TX-101").strip().upper()
    pending = st.session_state.get("review_pending", False)
    st.button(
        "Request review",
        type="primary",
        disabled=pending,
        on_click=st.session_state.__setitem__,
        args=("review_pending", True),
    )
    if pending:
        st.session_state.pop("review", None)
        try:
            with st.spinner("Reviewing ticket..."):
                review = api_post(
                    API_URL,
                    "/reviews",
                    {"ticket_id": ticket_id},
                    authenticated=True,
                )
            if review is not None:
                st.session_state.review = review
        finally:
            st.session_state.review_pending = False
        st.rerun()

    review = st.session_state.get("review")
    if review:
        show_review(review)


def show_review(review: dict):
    report = review.get("report") or {}
    assessment = report.get("ticket_assessment")
    has_citations = any(
        finding.get("spec_indices") for finding in (assessment or {}).get("findings", [])
    )
    feedback = None
    if has_citations:
        feedback = api_get(f"/reviews/{review['id']}/feedback")
        if feedback is not None and not isinstance(feedback, list):
            st.error("The feedback response has an unexpected format.")
            feedback = None
    st.divider()
    title = report.get("title")
    st.subheader(f"{review['ticket_id']}: {title}" if title else review["ticket_id"])
    mode = "live" if report.get("mode") == "llm" else report.get("mode")
    has_assessment = assessment is not None
    st.markdown(f"**Status:** `{review['status']}` · **Mode:** {mode}")
    if review["status"] == "blocked":
        st.error(report.get("summary"))
    else:
        st.info(report.get("summary"))

    for item in report.get("criteria", []):
        with st.container(border=True):
            if has_assessment:
                st.markdown(f"**{item['criterion_id']}**")
            else:
                st.markdown(f"**{item['criterion_id']}** · `{item['status']}`")
            st.write(item["text"])
            if item.get("question"):
                st.warning(item["question"])
            if not has_assessment:
                st.caption(f"{item['rationale']} Next: {item['next_action']}")

    if assessment:
        st.subheader("Ticket review findings")
        st.info(assessment["summary"])
        for finding_index, finding in enumerate(assessment["findings"]):
            with st.container(border=True):
                target = finding.get("criterion_id") or "Ticket"
                st.markdown(f"**{target}** · `{finding['category']}`")
                st.write(finding["explanation"])
                st.warning(finding["question"])
                evidence = []
                if finding.get("spec_indices"):
                    evidence = api_get(
                        f"/reviews/{review['id']}/findings/{finding_index}/evidence"
                    )
                    if evidence is not None and not isinstance(evidence, list):
                        st.error("The evidence response has an unexpected format.")
                        evidence = None
                elif finding.get("spec_evidence") and finding.get("spec_indices") is None:
                    st.info("Sources are unavailable for this older review; request a new review.")
                for citation_index, item in enumerate(evidence or []):
                    passage = item["passage"]
                    with st.expander(
                        f"Specification: {passage['source']} {passage.get('section') or ''}"
                    ):
                        st.caption(
                            f"Version: {passage['version']} · "
                            f"Line: {passage.get('line') or 'unknown'} · "
                            f"Hash: {passage['content_hash']}"
                        )
                        st.markdown(passage["excerpt"])
                        if passage.get("truncated"):
                            st.caption("Excerpt truncated.")
                        show_feedback(
                            review["id"], feedback, "evidence", citation_index, finding, finding_index
                        )

    scope = report.get("scope") or {}
    if scope.get("test_files"):
        with st.expander("Inspected scope"):
            st.caption(f"Commit: {scope.get('sut_revision') or 'not configured'}")
            st.table(
                [
                    {"File": file["path"], "Test": test["name"], "Line": test["line"]}
                    for file in scope["test_files"]
                    for test in file["tests"]
                ]
            )
    for note in report.get("notes", []):
        st.caption(f"Note: {note}")


def show_feedback(review_id, feedback, target_type, citation_index, expected, finding_index=None):
    if feedback is None:
        return
    selected = next(
        (
            item for item in feedback
            if item["target_type"] == target_type
            and item["citation_index"] == citation_index
            and item["finding_index"] == finding_index
        ),
        None,
    )
    vote = selected["my_vote"] if selected else None
    helpful_count = selected["helpful_count"] if selected else 0
    not_helpful_count = selected["not_helpful_count"] if selected else 0
    st.caption(f"Helpful: {helpful_count} · Not helpful: {not_helpful_count}")
    st.caption(
        "Your feedback: "
        + ("Helpful" if vote is True else "Not helpful" if vote is False else "Not rated")
    )
    with st.container(horizontal=True, gap="small"):
        for label, value in (("Helpful", True), ("Not helpful", False)):
            if st.button(
                label,
                key=f"feedback-{review_id}-{target_type}-{finding_index}-{citation_index}-{value}",
                disabled=vote is value,
            ):
                result = api_post(
                    API_URL,
                    f"/reviews/{review_id}/feedback",
                    {
                        "target_type": target_type,
                        "citation_index": citation_index,
                        "finding_index": finding_index,
                        "helpful": value,
                        "expected": expected,
                    },
                    authenticated=True,
                )
                if result is not None:
                    st.rerun()
