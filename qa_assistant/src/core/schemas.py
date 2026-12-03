from operator import add
from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from typing_extensions import Self
from typing import Annotated, TypedDict


# CodeAnalysisRequest
class CodeAnalysisRequest(BaseModel):
    code: str = Field(description="Python code to be analyzed")
    session_id: str = Field(description="Session ID for the code analysis request")


class CodeAnalysisResult(BaseModel):
    is_optimal: bool = Field(description="Indicates if the code is optimal")
    issues: str = Field(description="Identified issues in the code")
    improvements: str = Field(description="Suggested improvements for the code")

    @field_validator("issues", "improvements")
    @classmethod
    def replace_empty_analysis_text(cls, value: str) -> str:
        return value if value.strip() else "none"


# UnitTestGenerationRequest
class UnitTestGenerationRequest(BaseModel):
    function: str = Field(description="Python function for which to generate a test")
    session_id: str = Field(
        description="Session ID for the unit test generation request"
    )


# GeneratedTestResult
class GeneratedTestResult(BaseModel):
    test: str = Field(description="Generated pytest unit test")


# TestExplanationRequest
class TestExplanationRequest(BaseModel):
    test: str = Field(description="Pytest unit test to be explained")
    session_id: str = Field(description="Session ID for the test explanation request")


# TestExplanationResult
class TestExplanationResult(BaseModel):
    explanation: str = Field(
        description="Detailed and pedagogical explanation of the test"
    )


# FreeConversationResult
class FreeConversationResponse(BaseModel):
    response: str = Field(description="Response from the LLM for free conversation")


# FullPipelineRequest
class FullPipelineRequest(BaseModel):
    code: str = Field(
        description="Python code to be analyzed and for which to generate a test, in case it is not optimal"
    )
    session_id: str = Field(description="Session ID for the full pipeline request")


class ChatInput(BaseModel):
    message: str = Field(description="Message for chat with the LLM")
    config: dict = Field(description="Configuration for the chat session with the LLM")


class HistoryInput(BaseModel):
    history_type: str = Field(description="Type of chat history to retrieve")
    session_id: str = Field(description="Session ID for retrieving chat history")


class UserCredentials(BaseModel):
    username: str = Field(..., min_length=3, max_length=20)
    password: SecretStr = Field(..., min_length=8)


class RegisterUser(UserCredentials):
    password_confirm: SecretStr

    @model_validator(mode="after")
    def passwords_match(self) -> Self:
        if self.password.get_secret_value() != self.password_confirm.get_secret_value():
            raise ValueError("Passwords do not match")
        return self


class PipelineHistoryState(TypedDict, total=False):
    entry: dict
    history: Annotated[list[dict], add]
