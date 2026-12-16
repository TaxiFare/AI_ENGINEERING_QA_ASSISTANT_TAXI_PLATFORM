from backend.api.assistant_api.core.chains import (
    code_analysis_chain,
    unit_test_generation_chain,
    test_explanation_chain,
)
from backend.api.assistant_api.agents.chat_agent import chat_agent
from backend.api.assistant_api.memory.memory import alice_config, bob_config, charlie_config

text = """python
def add(a, b):
    return a + b
"""

test = """python
import pytest
# Adjust the import path according to where the add function is defined
# For example, if add is in a module named my_module, use: from my_module import add
from __main__ import add

def test_add_positive_numbers():
    assert add(2, 3) == 5
    assert add(10, 15) == 25

def test_add_negative_and_zero():
    assert add(-1, -1) == -2
    assert add(-5, 5) == 0
    assert add(0, 0) == 0
"""


# code analysis
print("=== Code Analysis ===")
analysis = code_analysis_chain.invoke({"code": text})
print("is_optimal:", analysis.is_optimal)
print("issues:", analysis.issues)
print("improvements:", analysis.improvements)
print("\n\n")

# unit test generation
print("=== Unit Test Generation ===")
unit_test = unit_test_generation_chain.invoke({"function": text})
print("test:", unit_test.test)
print("\n\n")

# test explanation
print("=== Test Explanation ===")
test_explanation = test_explanation_chain.invoke({"test": test})
print("explanation:", test_explanation.explanation)
print("\n\n")

# free conversation
print("=== Free Conversation ===")
free_conversation = chat_agent.invoke(
    {"messages": [{"role": "user", "content": "Hello, my name is Alice."}]},
    config=alice_config,
)
print("response:", free_conversation["structured_response"])
print("\n\n")

free_conversation = chat_agent.invoke(
    {"messages": [{"role": "user", "content": "What's my name?"}]},
    config=alice_config,
)
print("response:", free_conversation["structured_response"])
print("\n\n")
