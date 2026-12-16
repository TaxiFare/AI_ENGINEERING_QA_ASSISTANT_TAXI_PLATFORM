import pytest
from pydantic import ValidationError

from backend.api.assistant_api.core.schemas import CodeAnalysisResult


@pytest.mark.parametrize("empty", ["", " \n\t"])
def test_analysis_empty_fields_are_none_text(empty):
    result = CodeAnalysisResult(is_optimal=True, issues=empty, improvements=empty)

    assert result.model_dump() == {
        "is_optimal": True,
        "issues": "none",
        "improvements": "none",
    }


def test_analysis_keeps_nonempty_fields_and_rejects_null():
    result = CodeAnalysisResult(is_optimal=False, issues=" issue ", improvements=" suggestion ")
    assert result.issues == " issue "
    assert result.improvements == " suggestion "

    with pytest.raises(ValidationError):
        CodeAnalysisResult(is_optimal=True, issues=None, improvements="none")
