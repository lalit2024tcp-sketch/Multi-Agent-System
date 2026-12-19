"""General deterministic calculator tool; exposed through tool registration policy."""

from pydantic import ValidationError

from app.schemas.calculator import CalculatorInput, CalculatorResult
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.calculator import CalculatorInputError, calculate


def calculator(expression: str) -> ToolResponse:
    """Calculate a bounded basic arithmetic expression without evaluating code."""
    try:
        request = CalculatorInput.model_validate({"expression": expression})
    except (ValidationError, TypeError):
        return ToolResponse(status=ToolResponseStatus.VALIDATION_ERROR,
                            error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message="Invalid calculator expression"))
    try:
        result = calculate(request.expression)
    except CalculatorInputError:
        return ToolResponse(status=ToolResponseStatus.VALIDATION_ERROR,
                            error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message="Expression is unsupported or mathematically invalid"))
    payload = CalculatorResult(expression=request.expression, result=result)
    return ToolResponse(status=ToolResponseStatus.SUCCESS, data=payload.model_dump())
