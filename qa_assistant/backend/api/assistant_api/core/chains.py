from backend.api.assistant_api.core.llm import llm
from backend.api.assistant_api.core.schemas import (
    CodeAnalysisResult,
    GeneratedTestResult,
    TestExplanationResult,
)
from backend.api.assistant_api.prompts.prompts import (
    code_analysis_prompt,
    unit_test_generation_prompt,
    test_explanation_prompt,
)

from backend.api.assistant_api.memory.memory import checkpointer

# Chains
# Code analysis chain
# uses the analysis prompt, sends the request to the LLM, then structures the response.
code_analysis_chain = code_analysis_prompt | llm.with_structured_output(
    CodeAnalysisResult, method="json_schema"
)


# Unit test generation chain
# takes a Python function as input and returns a pytest unit test.
unit_test_generation_chain = unit_test_generation_prompt | llm.with_structured_output(
    GeneratedTestResult, method="json_schema"
)


# Test explanation chain
# transforms a Python test into a clear and pedagogical explanation.
test_explanation_chain = test_explanation_prompt | llm.with_structured_output(
    TestExplanationResult, method="json_schema"
)
