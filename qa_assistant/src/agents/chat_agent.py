import os
from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy
from src.prompts.prompts import free_conversation_prompt
from src.core.schemas import FreeConversationResponse
from src.memory.memory import checkpointer

load_dotenv()

TOOLS = []

# Free conversation agent
# allows for open-ended dialogue with the LLM.
chat_agent = create_agent(
    model=os.getenv("CHAT_MODEL", "groq:openai/gpt-oss-120b"),
    tools=[],
    system_prompt=free_conversation_prompt.messages[0].format(),
    response_format=ProviderStrategy(FreeConversationResponse),
    checkpointer=checkpointer,
)
