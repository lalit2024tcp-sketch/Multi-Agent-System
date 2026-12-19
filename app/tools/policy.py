"""Authorized policy search tool; retrieves excerpts without interpreting them."""

from pydantic import ValidationError

from app.core.authorization_policy import Operation, ResourceType
from app.schemas.policy import PolicySearchInput
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.policy import PolicyRetrievalFailure, search_policy_documents
from app.services.tool_authorization import ToolAuthorizationContext, authorized_tool


@authorized_tool(ResourceType.POLICY, Operation.SEARCH, resource_id_arg=None, fields_arg=None)
def _guarded_policy_search(query: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None) -> ToolResponse:
    assert _tool_authorization_context is not None
    try:
        results = search_policy_documents(query)
    except PolicyRetrievalFailure:
        return ToolResponse(status=ToolResponseStatus.ERROR,
                            error=ToolError(code=ToolErrorCode.EXECUTION_ERROR, message="Policy search could not be completed"))
    if not results:
        return ToolResponse(status=ToolResponseStatus.NOT_FOUND,
                            error=ToolError(code=ToolErrorCode.NOT_FOUND, message="No matching policy excerpts were found"))
    return ToolResponse(status=ToolResponseStatus.SUCCESS, data=[item.model_dump() for item in results])


def policy_search(query: str) -> ToolResponse:
    try:
        validated = PolicySearchInput.model_validate({"query": query})
    except (ValidationError, TypeError):
        return ToolResponse(status=ToolResponseStatus.VALIDATION_ERROR,
                            error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message="Invalid policy search query"))
    return _guarded_policy_search(validated.query)
