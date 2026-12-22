"""Approval UI behavior without a running API or Streamlit server."""

from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest

from app.frontend import approvals_ui
from app.frontend.api_client import APIClientError


class Rerun(Exception):
    pass


@pytest.fixture
def ui(monkeypatch):
    streamlit = MagicMock()
    streamlit.session_state = {}
    streamlit.button.return_value = False
    def columns(count):
        result = [MagicMock() for _ in range(count)]
        for column in result:
            column.button.return_value = False
        return result

    streamlit.columns.side_effect = columns
    streamlit.spinner.side_effect = lambda *args: nullcontext()
    streamlit.rerun.side_effect = Rerun
    monkeypatch.setattr(approvals_ui, "st", streamlit)
    return streamlit, MagicMock()


def record():
    return {"approval_id": 7, "expense_id": "EXP-1", "status": "Pending",
            "requester_id": "EMP-1", "requester_name": "Alex",
            "expense": {"department": "Finance", "amount": 25, "currency": "USD"}}


def test_empty_list_and_refresh(ui):
    st, client = ui
    client.get.return_value = {"approvals": []}
    st.button.return_value = True
    approvals_ui.show_approvals(client, "EMP-2")
    st.info.assert_called_once()
    st.spinner.assert_called_once()
    st.caption.assert_called_with("Approval list refreshed.")


def test_list_displays_requester_id(ui):
    st, client = ui
    client.get.return_value = {"approvals": [record()]}
    approvals_ui.show_approvals(client, "EMP-2")
    assert any("Alex" in str(call) and "EMP-1" in str(call)
               for call in st.caption.call_args_list)


@pytest.mark.parametrize("status", [404, 503])
def test_api_errors_keep_decision_for_retry(ui, status):
    st, client = ui
    st.session_state.update(approval_owner="EMP-2", approval_selected=7, approval_action="reject")
    client.get.return_value = record()
    client.post.side_effect = APIClientError("failed", status_code=status)
    original_columns = st.columns.side_effect

    def columns(count):
        result = original_columns(count)
        result[0].button.side_effect = lambda label: label == "Confirm reject"
        return result

    st.columns.side_effect = columns
    approvals_ui.show_approvals(client, "EMP-2")
    assert st.session_state["approval_action"] == "reject"
    st.error.assert_called_once()
    client.post.assert_called_once_with("/approvals/decision",
        headers={"X-Simulated-Employee-ID": "EMP-2"}, json={"approval_id": 7, "decision": "reject"})


def test_success_clears_selection_and_reports_result(ui):
    st, client = ui
    st.session_state.update(approval_owner="EMP-2", approval_selected=7, approval_action="approve")
    client.get.return_value = record()
    client.post.return_value = {"approval_id": 7, "status": "Approved"}
    original_columns = st.columns.side_effect

    def columns(count):
        result = original_columns(count)
        result[0].button.side_effect = lambda label: label == "Confirm approve"
        return result

    st.columns.side_effect = columns
    with pytest.raises(Rerun):
        approvals_ui.show_approvals(client, "EMP-2")
    assert "approval_selected" not in st.session_state
    assert "approval_action" not in st.session_state
    assert "Approved" in st.session_state["approval_notice"]


@pytest.mark.parametrize("response", [None, {}, {"approvals": None},
    {"approvals": [None]}, {"approvals": [{"approval_id": 7, "status": []}]}])
def test_malformed_list_is_reported(ui, response):
    st, client = ui
    client.get.return_value = response
    approvals_ui.show_approvals(client, "EMP-2")
    st.error.assert_called_once()


def test_malformed_decision_preserves_action(ui):
    st, client = ui
    st.session_state.update(approval_owner="EMP-2", approval_selected=7, approval_action="approve")
    client.get.return_value = record()
    client.post.return_value = {}
    original_columns = st.columns.side_effect

    def columns(count):
        result = original_columns(count)
        result[0].button.side_effect = lambda label: label == "Confirm approve"
        return result

    st.columns.side_effect = columns
    approvals_ui.show_approvals(client, "EMP-2")
    assert st.session_state["approval_action"] == "approve"
    st.error.assert_called_once()


def test_identity_switch_clears_selection_and_action(ui):
    st, client = ui
    st.session_state.update(approval_owner="EMP-1", approval_selected=7, approval_action="approve")
    client.get.return_value = {"approvals": []}
    approvals_ui.show_approvals(client, "EMP-2")
    assert "approval_selected" not in st.session_state
    assert "approval_action" not in st.session_state
    client.get.assert_called_once_with("/approvals", headers={"X-Simulated-Employee-ID": "EMP-2"})
