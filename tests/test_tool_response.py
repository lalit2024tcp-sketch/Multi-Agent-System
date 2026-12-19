import pytest
from pydantic import ValidationError

from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus


def test_success_response_validates_and_serializes():
    result = ToolResponse(status="success", data={"employee_id": "E-1"}, message="Found")
    assert result.model_dump(mode="json") == {
        "status": "success", "data": {"employee_id": "E-1"}, "error": None, "message": "Found"
    }


def test_not_found_response_validates():
    assert ToolResponse(status="not_found", error={"code": "not_found", "message": "No record found"})


def test_validation_error_response_validates():
    assert ToolResponse(status="validation_error", error={"code": "validation_error", "message": "Invalid input"})


def test_general_execution_error_response_validates():
    assert ToolResponse(status="error", error={"code": "execution_error", "message": "Unable to complete request"})


def test_invalid_status_rejected():
    with pytest.raises(ValidationError):
        ToolResponse(status="denied")


def test_missing_status_rejected():
    with pytest.raises(ValidationError):
        ToolResponse()


def test_invalid_error_structure_and_code_rejected():
    with pytest.raises(ValidationError):
        ToolError(code="secret", message="No")
    with pytest.raises(ValidationError):
        ToolError(code="execution_error")


@pytest.mark.parametrize("values", [
    {"status": "success", "error": {"code": "execution_error", "message": "failed"}},
    {"status": "not_found", "error": {"code": "execution_error", "message": "failed"}},
    {"status": "error", "error": {"code": "execution_error", "message": "failed"}, "data": {"secret": 1}},
    {"status": "not_found"},
])
def test_contradictory_responses_rejected(values):
    with pytest.raises(ValidationError):
        ToolResponse(**values)


def test_messages_are_serialized_as_safe_contract_fields():
    response = ToolResponse(status=ToolResponseStatus.ERROR, error=ToolError(
        code=ToolErrorCode.EXECUTION_ERROR, message="Unable to complete request"
    ))
    serialized = response.model_dump_json()
    assert "Traceback" not in serialized
    assert "SELECT" not in serialized
    assert "Unable to complete request" in serialized
