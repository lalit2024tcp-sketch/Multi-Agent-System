from contextlib import contextmanager
from unittest.mock import patch

import pytest

from app.schemas.identity import EmployeeIdentity
from app.schemas.policy import PolicySearchInput
from app.core.text import search_tokens
from app.schemas.tool_response import ToolResponseStatus
from app.services import policy as policy_service
from app.services import tool_authorization as guard
from app.services.tool_authorization import ToolAuthorizationDenied, trusted_identity_scope
from app.tools import policy as policy_tool
from app.tools.policy import policy_search


@contextmanager
def scope(role="EMPLOYEE", status="Active", employee_id="EMP-1001"):
    identity = EmployeeIdentity(employee_id=employee_id, role=role, employment_status=status)
    with patch.object(guard, "resolve_simulated_identity", return_value=identity):
        with trusted_identity_scope(employee_id):
            yield


def test_input_contract_rejects_empty_long_and_extra():
    assert PolicySearchInput(query=" leave ").query == "leave"
    for value in ("", "   ", "x" * 501):
        with pytest.raises(ValueError):
            PolicySearchInput(query=value)
    with pytest.raises(ValueError):
        PolicySearchInput(query="policy", role="HR_ADMIN")
    with pytest.raises(ValueError):
        PolicySearchInput(query="!!!")
    for query in ("---", "'''", "___"):
        with pytest.raises(ValueError):
            PolicySearchInput(query=query)
    for query in ("Wi-Fi", "work-from-home", "employee's"):
        assert PolicySearchInput(query=query).query == query


@pytest.mark.parametrize("value,expected", [
    ("---", set()), ("'''", set()), ("___", set()),
    ("Wi-Fi", {"wi-fi"}), ("work-from-home", {"work-from-home"}),
    ("employee's", {"employee's"}), ("IT", {"it"}), ("WiFi", {"wifi"}),
])
def test_shared_search_tokenizer(value, expected):
    assert search_tokens(value) == expected


def test_retrieves_grounded_policy_excerpts_with_source_and_page():
    with scope():
        response = policy_search("annual leave entitlement")
    assert response.status is ToolResponseStatus.SUCCESS
    assert len(response.data) <= policy_service.MAX_RESULTS
    assert all(item["source"].endswith(".pdf") and item["page"] >= 1 for item in response.data)
    assert all(len(item["excerpt"]) <= policy_service.MAX_EXCERPT_LENGTH for item in response.data)
    assert all(0 < item["score"] <= 1 for item in response.data)


@pytest.mark.parametrize("role", ["EMPLOYEE", "MANAGER", "HR_ADMIN", "FINANCE_ADMIN", "IT_ADMIN"])
def test_authorized_roles_can_search(role):
    with scope(role):
        result = policy_search("expense reimbursement")
    assert result.status in (ToolResponseStatus.SUCCESS, ToolResponseStatus.NOT_FOUND)


def test_system_admin_and_inactive_denied_before_retrieval(monkeypatch):
    called = []
    monkeypatch.setattr(policy_tool, "search_policy_documents", lambda query: called.append(query) or [])
    with scope("SYSTEM_ADMIN"):
        with pytest.raises(ToolAuthorizationDenied):
            policy_search("leave")
    with scope("EMPLOYEE", "Inactive"):
        with pytest.raises(ToolAuthorizationDenied):
            policy_search("leave")
    assert not called


def test_on_leave_employee_can_read_policy(monkeypatch):
    monkeypatch.setattr(policy_tool, "search_policy_documents", lambda query: [])
    with scope("EMPLOYEE", "On Leave"):
        response = policy_search("general policy")
    assert response.status is ToolResponseStatus.NOT_FOUND


def test_no_results_and_extraction_failure_are_distinct(monkeypatch):
    monkeypatch.setattr(policy_tool, "search_policy_documents", lambda query: [])
    with scope():
        assert policy_search("no possible matching terms") .status is ToolResponseStatus.NOT_FOUND
    monkeypatch.setattr(policy_tool, "search_policy_documents", lambda query: (_ for _ in ()).throw(policy_service.PolicyRetrievalFailure("private")))
    with scope():
        error = policy_search("leave")
    assert error.status is ToolResponseStatus.ERROR
    assert "private" not in error.model_dump_json()


def test_empty_and_unreadable_pdf_are_not_empty_success(monkeypatch, tmp_path):
    class EmptyReader:
        pages = []
    monkeypatch.setattr(policy_service, "PdfReader", lambda _path: EmptyReader())
    with pytest.raises(policy_service.PolicyRetrievalFailure):
        policy_service._extract_pages(tmp_path / "empty.pdf")


def test_extraction_failure_bubbles_as_controlled_failure(monkeypatch):
    monkeypatch.setattr(policy_service, "PdfReader", lambda _path: (_ for _ in ()).throw(OSError("unreadable")))
    with pytest.raises(policy_service.PolicyRetrievalFailure):
        policy_service.search_policy_documents("leave")


@pytest.mark.parametrize("query,should_match", [("net", False), ("internet", True), ("IT", True), ("it", True)])
def test_policy_uses_exact_casefolded_tokens(monkeypatch, tmp_path, query, should_match):
    root = tmp_path / "data" / "policies"
    root.mkdir(parents=True)
    (root / "only.pdf").write_bytes(b"fixture")
    monkeypatch.setattr(policy_service, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(policy_service, "POLICY_FILES", ("only.pdf",))
    monkeypatch.setattr(policy_service, "_extract_pages", lambda _path: ["The internet and IT policy."])
    results = policy_service.search_policy_documents(query)
    assert bool(results) is should_match


def test_tool_does_not_accept_caller_fields_or_identity_kwargs():
    with scope():
        with pytest.raises(TypeError):
            policy_search("leave", role="HR_ADMIN")
