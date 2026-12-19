"""Authorized knowledge-base search tool; informational excerpts only."""

from pydantic import ValidationError

from app.core.authorization_policy import Operation, ResourceType
from app.schemas.knowledge_base import KnowledgeBaseSearchInput
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.knowledge_base import KnowledgeBaseRetrievalFailure, search_knowledge_base
from app.services.tool_authorization import ToolAuthorizationContext, authorized_tool


@authorized_tool(ResourceType.KNOWLEDGE_BASE, Operation.SEARCH, resource_id_arg=None, fields_arg=None)
def _guarded_search(query: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None) -> ToolResponse:
    assert _tool_authorization_context is not None
    try:
        results = search_knowledge_base(query)
    except KnowledgeBaseRetrievalFailure:
        return ToolResponse(status=ToolResponseStatus.ERROR,
                            error=ToolError(code=ToolErrorCode.EXECUTION_ERROR, message="Knowledge search could not be completed"))
    if not results:
        return ToolResponse(status=ToolResponseStatus.NOT_FOUND,
                            error=ToolError(code=ToolErrorCode.NOT_FOUND, message="No matching knowledge excerpts were found"))
    return ToolResponse(status=ToolResponseStatus.SUCCESS, data=[result.model_dump() for result in results])


def knowledge_base_search(query: str) -> ToolResponse:
    try:
        validated = KnowledgeBaseSearchInput.model_validate({"query": query})
    except (ValidationError, TypeError):
        return ToolResponse(status=ToolResponseStatus.VALIDATION_ERROR,
                            error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message="Invalid knowledge search query"))
    return _guarded_search(validated.query)
