import os
import sqlite3

from src.core.schemas import PipelineHistoryState
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from langgraph.graph import END, START, StateGraph

serializer = JsonPlusSerializer(
    allowed_msgpack_modules=[
        (
            "src.core.schemas",
            "FreeConversationResponse",
        ),
        (
            "src.core.schemas",
            "CodeAnalysisResult",
        ),
        (
            "src.core.schemas",
            "GeneratedTestResult",
        ),
        (
            "src.core.schemas",
            "TestExplanationResult",
        ),
    ]
)

database_path = os.getenv("CHECKPOINT_DATABASE_PATH")
if database_path is not None:
    if not database_path.strip():
        raise ValueError("CHECKPOINT_DATABASE_PATH must not be empty")
    checkpointer = SqliteSaver(
        sqlite3.connect(database_path, check_same_thread=False), serde=serializer
    )
else:
    checkpointer = InMemorySaver(serde=serializer)

alice_config = {"configurable": {"thread_id": "alice"}}
bob_config = {"configurable": {"thread_id": "bob"}}
charlie_config = {"configurable": {"thread_id": "charlie"}}


def save_pipeline_entry(state: PipelineHistoryState):
    return {"history": [state["entry"]]}


builder = StateGraph(PipelineHistoryState)
builder.add_node("save", save_pipeline_entry)
builder.add_edge(START, "save")
builder.add_edge("save", END)

pipeline_history = builder.compile(checkpointer=checkpointer)
