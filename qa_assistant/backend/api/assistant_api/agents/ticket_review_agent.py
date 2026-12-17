"""Model adapter for ticket review."""

import json

from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.language_models.chat_models import BaseChatModel

from backend.api.assistant_api.core.schemas import Assessment
from backend.api.assistant_api.domain.models import RelatedDoneTicket, RetrievedPassage, Ticket
from backend.api.assistant_api.prompts.prompts import ticket_review_prompt
from backend.api.assistant_api.store.documents import refuse_held_out
from backend.api.assistant_api.workflow.assessment import AssessmentValidationCode


class LLMAssessor:
    def __init__(
        self, model: BaseChatModel, retry_model: BaseChatModel | None = None
    ):
        self._agent = self._create_agent(model)
        self._retry_agent = (
            self._create_agent(retry_model) if retry_model is not None else self._agent
        )

    @staticmethod
    def _create_agent(model: BaseChatModel):
        return create_agent(
            model=model,
            tools=[],
            system_prompt=ticket_review_prompt.messages[0].format(),
            response_format=ProviderStrategy(Assessment),
        )

    def assess(
        self,
        ticket: Ticket,
        spec: list[RetrievedPassage],
        *,
        related_tickets: list[RelatedDoneTicket] | None = None,
        bypass_cache: bool = False,
        validation_code: AssessmentValidationCode | None = None,
    ) -> Assessment:
        for passage in spec:
            refuse_held_out(passage.source, passage.excerpt)
        for related in related_tickets or []:
            refuse_held_out(related.issue_url, related.excerpt)
        data = {
            "ticket": {
                "id": ticket.id,
                "title": ticket.title,
                "story": ticket.story,
                "acceptance_criteria": [
                    item.model_dump() for item in ticket.acceptance_criteria
                ],
            },
            "spec": [
                {"index": index, "section": p.section, "text": p.excerpt, "truncated": p.truncated}
                for index, p in enumerate(spec)
            ],
            "valid_spec_indices": list(range(len(spec))),
            "related_done_tickets": [
                {"ticket_id": p.ticket_id, "url": p.issue_url, "text": p.excerpt, "truncated": p.truncated}
                for p in related_tickets or []
            ],
        }
        if validation_code is not None:
            data["validation_feedback"] = validation_code.value
        payload = json.dumps(data, ensure_ascii=True)
        refuse_held_out("ticket", payload)
        messages = ticket_review_prompt.format_messages(payload=payload)
        agent = self._retry_agent if bypass_cache else self._agent
        response = agent.invoke({"messages": messages[1:]})
        return Assessment.model_validate(response["structured_response"])
