from contextlib import contextmanager
from unittest.mock import patch

import pytest

from app.schemas.identity import EmployeeIdentity
from app.schemas.knowledge_base import KnowledgeBaseSearchInput
from app.core.text import search_tokens
from app.schemas.tool_response import ToolResponseStatus
from app.services import knowledge_base as kb_service
from app.services import tool_authorization as guard
from app.services.tool_authorization import ToolAuthorizationDenied, trusted_identity_scope
from app.tools import knowledge_base as kb_tool
from app.tools.knowledge_base import knowledge_base_search


@contextmanager
def scope(role="EMPLOYEE", status="Active", employee_id="EMP-1001"):
    actor = EmployeeIdentity(employee_id=employee_id, role=role, employment_status=status)
    with patch.object(guard, "resolve_simulated_identity", return_value=actor):
        with trusted_identity_scope(employee_id):
            yield


def test_input_contract():
    assert KnowledgeBaseSearchInput(query=" WiFi ").query == "WiFi"
    for query in ("", "  ", "x" * 501):
        with pytest.raises(ValueError):
            KnowledgeBaseSearchInput(query=query)
    with pytest.raises(ValueError):
        KnowledgeBaseSearchInput(query="vpn", role="IT_ADMIN")
    with pytest.raises(ValueError):
        KnowledgeBaseSearchInput(query="!!!")
    for query in ("---", "'''", "___"):
        with pytest.raises(ValueError):
            KnowledgeBaseSearchInput(query=query)
    for query in ("Wi-Fi", "work-from-home", "employee's"):
        assert KnowledgeBaseSearchInput(query=query).query == query


def test_search_returns_grounded_heading_and_source_with_bounded_score():
    with scope():
        result = knowledge_base_search("office Wi-Fi network not visible")
    assert result.status is ToolResponseStatus.SUCCESS
    assert len(result.data) <= kb_service.MAX_RESULTS
    assert any(row["source"] == "wifi_troubleshooting.md" for row in result.data)
    assert all(row["heading"] and row["excerpt"] and 0 < row["score"] <= 1 for row in result.data)
    assert all(len(row["excerpt"]) <= kb_service.MAX_EXCERPT_LENGTH for row in result.data)
    assert sum(len(str(row)) for row in result.data) < 8000


def test_deterministic_order_and_score(tmp_path, monkeypatch):
    monkeypatch.setattr(kb_service, "KNOWLEDGE_BASE_FILES", ("a.md", "b.md"))
    monkeypatch.setattr(kb_service, "PROJECT_ROOT", tmp_path)
    root = tmp_path / "data" / "knowledge_base"
    root.mkdir(parents=True)
    (root / "a.md").write_text("# Alpha\n\nWiFi setup steps", encoding="utf-8")
    (root / "b.md").write_text("# Beta\n\nWiFi setup steps", encoding="utf-8")
    results = kb_service.search_knowledge_base("wifi setup")
    assert [item.source for item in results] == ["a.md", "b.md"]
    assert [item.score for item in results] == [1.0, 1.0]


@pytest.mark.parametrize("query,should_match", [("net", False), ("internet", True), ("it", False), ("WiFi", True), ("wifi", True)])
def test_knowledge_base_uses_exact_casefolded_tokens(tmp_path, monkeypatch, query, should_match):
    monkeypatch.setattr(kb_service, "KNOWLEDGE_BASE_FILES", ("guide.md",))
    monkeypatch.setattr(kb_service, "PROJECT_ROOT", tmp_path)
    root = tmp_path / "data" / "knowledge_base"
    root.mkdir(parents=True)
    (root / "guide.md").write_text("# Internet WiFi Guide\n\nThe internet is useful.", encoding="utf-8")
    assert bool(kb_service.search_knowledge_base(query)) is should_match


def test_it_does_not_match_substring_security_but_exact_it_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(kb_service, "KNOWLEDGE_BASE_FILES", ("guide.md",))
    monkeypatch.setattr(kb_service, "PROJECT_ROOT", tmp_path)
    root = tmp_path / "data" / "knowledge_base"
    root.mkdir(parents=True)
    (root / "guide.md").write_text("# Security Guide\n\nSecurity practices protect accounts.\n\n# IT Support\n\nIT can assist with access.", encoding="utf-8")
    assert kb_service.search_knowledge_base("it")
    (root / "guide.md").write_text("# Security Guide\n\nSecurity practices protect accounts.", encoding="utf-8")
    assert kb_service.search_knowledge_base("it") == []
    assert kb_service.search_knowledge_base("security")


@pytest.mark.parametrize("role", ["EMPLOYEE", "MANAGER", "HR_ADMIN", "FINANCE_ADMIN", "IT_ADMIN"])
def test_roles_granted_kb_search(role):
    with scope(role):
        response = knowledge_base_search("password reset")
    assert response.status in (ToolResponseStatus.SUCCESS, ToolResponseStatus.NOT_FOUND)


def test_system_admin_and_inactive_denied_before_search(monkeypatch):
    calls = []
    monkeypatch.setattr(kb_tool, "search_knowledge_base", lambda q: calls.append(q) or [])
    with scope("SYSTEM_ADMIN"):
        with pytest.raises(ToolAuthorizationDenied):
            knowledge_base_search("wifi")
    with scope("EMPLOYEE", "Inactive"):
        with pytest.raises(ToolAuthorizationDenied):
            knowledge_base_search("wifi")
    assert not calls


def test_on_leave_read_only_search_is_allowed(monkeypatch):
    monkeypatch.setattr(kb_tool, "search_knowledge_base", lambda q: [])
    with scope("EMPLOYEE", "On Leave"):
        assert knowledge_base_search("wifi").status is ToolResponseStatus.NOT_FOUND


def test_no_match_and_source_failure_are_distinct(monkeypatch):
    monkeypatch.setattr(kb_tool, "search_knowledge_base", lambda q: [])
    with scope():
        assert knowledge_base_search("zzqvno-match").status is ToolResponseStatus.NOT_FOUND
    monkeypatch.setattr(kb_tool, "search_knowledge_base", lambda q: (_ for _ in ()).throw(kb_service.KnowledgeBaseRetrievalFailure("private")))
    with scope():
        response = knowledge_base_search("wifi")
    assert response.status is ToolResponseStatus.ERROR and "private" not in response.model_dump_json()


def test_empty_or_unreadable_source_fails_safely(tmp_path, monkeypatch):
    monkeypatch.setattr(kb_service, "KNOWLEDGE_BASE_FILES", ("empty.md",))
    monkeypatch.setattr(kb_service, "PROJECT_ROOT", tmp_path)
    root = tmp_path / "data" / "knowledge_base"
    root.mkdir(parents=True)
    (root / "empty.md").write_text("  ", encoding="utf-8")
    with pytest.raises(kb_service.KnowledgeBaseRetrievalFailure):
        kb_service.search_knowledge_base("wifi")


def test_public_tool_rejects_identity_and_output_selection_arguments():
    with scope():
        with pytest.raises(TypeError):
            knowledge_base_search("wifi", role="SYSTEM_ADMIN")
