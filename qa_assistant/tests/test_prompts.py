import pytest

from backend.api.assistant_api.prompts.prompts import (
    code_analysis_prompt,
    free_conversation_prompt,
    test_explanation_prompt,
    unit_test_generation_prompt,
)


@pytest.mark.parametrize(
    ("prompt", "variable", "prefix"),
    [
        (code_analysis_prompt, "code", "Code:\n"),
        (unit_test_generation_prompt, "function", "Function:\n"),
        (test_explanation_prompt, "test", "Test:\n"),
        (free_conversation_prompt, "conversation", "Conversation:\n"),
    ],
)
def test_prompt_formats_system_and_human_messages(prompt, variable, prefix):
    messages = prompt.format_messages(**{variable: "example"})

    assert [message.type for message in messages] == ["system", "human"]
    assert messages[0].content
    assert messages[1].content == f"{prefix}example"


def test_unit_test_prompt_rejects_non_function_input():
    system_message = unit_test_generation_prompt.format_messages(function="example")[0]

    assert "test field" in system_message.content
    assert "do not invent one" in system_message.content
