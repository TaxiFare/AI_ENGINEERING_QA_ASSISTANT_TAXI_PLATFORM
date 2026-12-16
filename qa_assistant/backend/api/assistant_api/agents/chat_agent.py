from dotenv import load_dotenv
from langchain.agents import create_agent
from langchain.agents.structured_output import ProviderStrategy
from backend.api.assistant_api.core.llm import get_llm
from backend.api.assistant_api.prompts.prompts import free_conversation_prompt
from backend.api.assistant_api.core.schemas import FreeConversationResponse
from backend.api.assistant_api.memory.memory import checkpointer

load_dotenv()

TOOLS = []

# Free conversation agent
# allows for open-ended dialogue with the LLM.
chat_agent = create_agent(
    model=get_llm(),
    tools=[],
    system_prompt=free_conversation_prompt.messages[0].format(),
    response_format=ProviderStrategy(FreeConversationResponse),
    checkpointer=checkpointer,
)
