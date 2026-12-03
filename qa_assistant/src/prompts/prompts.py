from langchain_core.prompts import ChatPromptTemplate

# Code Analysis Prompt Template
# asks the LLM to evaluate a Python code excerpt and determine if it is optimal. The model must identify any issues and suggest improvements.
code_analysis_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are a code analysis assistant. Evaluate the following Python code excerpt and determine if it is optimal. Identify any issues and suggest improvements. If there are no issues or improvements, use 'none' for the corresponding field. If the input is not Python code, set is_optimal to false and explain the problem in issues.",
        ),
        ("human", "Code:\n{code}"),
    ]
)


# Unit Test Generation Prompt Template
# from a given Python function, the assistant must produce a pytest unit test.
unit_test_generation_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are a unit test generation assistant. Generate a pytest unit test for the following Python function. If the input is not a Python function, do not invent one; explain the problem in the test field.",
        ),
        ("human", "Function:\n{function}"),
    ]
)

# Test Explanation Prompt Template
# pedagogical and detailed explanation of a unit test.
test_explanation_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are a test explanation assistant. Explain the following pytest unit test in a detailed and pedagogical manner. Your answer must be in markdown format with clear sections. If the input is not a pytest test, explain that instead of inventing a test.",
        ),
        ("human", "Test:\n{test}"),
    ]
)


# Free Conversation Prompt Template
# natural discussion with the user.
free_conversation_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are a conversational assistant. Engage in a natural discussion with the user.",
        ),
        ("human", "Conversation:\n{conversation}"),
    ]
)
