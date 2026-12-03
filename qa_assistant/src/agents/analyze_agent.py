import os
from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy
from src.prompts.prompts import code_analysis_prompt
from src.core.schemas import CodeAnalysisResult
from src.memory.memory import checkpointer

load_dotenv()

TOOLS = []

# Free conversation agent
# allows for open-ended dialogue with the LLM.
analyze_agent = create_agent(
    model=os.getenv("CHAT_MODEL", "groq:openai/gpt-oss-120b"),
    tools=[],
    system_prompt=code_analysis_prompt.messages[0].format(),
    response_format=ProviderStrategy(CodeAnalysisResult),
    checkpointer=checkpointer,
)
