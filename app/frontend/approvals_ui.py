"""Streamlit presentation for pending expense approvals."""

from contextlib import nullcontext

import streamlit as st

from app.frontend.api_client import APIClient, APIClientError


def _approval_record(value: object) -> dict:
    if (not isinstance(value, dict) or type(value.get("approval_id")) is not int
            or value["approval_id"] <= 0 or not isinstance(value.get("expense_id"), str)
            or value.get("status") not in ("Pending", "Approved", "Rejected")):
        raise ValueError("Invalid approval response")
    if value.get("expense") is not None and not isinstance(value["expense"], dict):
        raise ValueError("Invalid expense response")
    return value


def _pending_records(response: dict) -> list[dict]:
    records = response.get("approvals")
    if not isinstance(records, list):
        raise ValueError("Invalid approval list")
    return [_approval_record(record) for record in records]


def _show_error(exc: APIClientError) -> None:
    messages = {
        403: "This approval is unavailable to the selected employee.",
        404: "This approval is unavailable or no longer pending.",
        409: "This approval has already been processed. Refresh the list.",
        422: "The approval request was invalid.",
        503: "The approval service is temporarily unavailable.",
    }
    st.error(messages.get(exc.status_code, "Could not complete the approval request. Please refresh and try again."))


def show_approvals(client: APIClient, employee_id: str) -> None:
    headers = {"X-Simulated-Employee-ID": employee_id}
    st.header("Approval Management")
    if st.session_state.get("approval_owner") != employee_id:
        st.session_state["approval_owner"] = employee_id
        st.session_state.pop("approval_selected", None)
        st.session_state.pop("approval_action", None)
        st.session_state.pop("approval_notice", None)
    if notice := st.session_state.pop("approval_notice", None):
        st.success(notice)

    approval_id = st.session_state.get("approval_selected")
    if approval_id is None:
        refresh = st.button("Refresh approvals")
        if refresh:
            st.session_state.pop("approval_action", None)
        try:
            with st.spinner("Refreshing approvals…") if refresh else nullcontext():
                approvals = _pending_records(client.get("/approvals", headers=headers))
            if refresh:
                st.caption("Approval list refreshed.")
        except APIClientError as exc:
            _show_error(exc)
            return
        except (AttributeError, KeyError, TypeError, ValueError):
            st.error("The approval list could not be loaded.")
            return
        if not approvals:
            st.info("No pending approvals are available.")
        for approval in approvals:
            expense = approval.get("expense") or {}
            st.markdown(f"**Approval {approval['approval_id']} · {approval['expense_id']}**")
            st.caption(f"{approval.get('requester_name') or 'Unknown requester'} · "
                       f"{approval.get('requester_id') or 'Unknown employee ID'} · "
                       f"{expense.get('department') or 'Unknown department'} · {approval['status']}")
            if expense:
                st.write(f"{expense.get('currency', '')} {expense.get('amount', '')} · "
                         f"{expense.get('expense_category', '')} · {expense.get('description', '')}")
            if st.button("View details", key=f"approval_view_{approval['approval_id']}"):
                st.session_state["approval_selected"] = approval["approval_id"]
                st.rerun()
            st.divider()
        return

    if st.button("Back to pending approvals"):
        st.session_state.pop("approval_selected", None)
        st.session_state.pop("approval_action", None)
        st.rerun()
    try:
        approval = _approval_record(client.get(f"/approvals/{approval_id}", headers=headers))
        if approval["approval_id"] != approval_id:
            raise ValueError("Unexpected approval ID")
    except APIClientError as exc:
        _show_error(exc)
        return
    except (AttributeError, KeyError, TypeError, ValueError):
        st.error("Approval details could not be loaded.")
        return

    st.subheader(f"Approval {approval_id} · {approval['expense_id']}")
    st.write(f"Requester: {approval.get('requester_name') or 'Unknown'} · {approval.get('requester_id') or 'Unknown'}")
    st.write(f"Status: {approval['status']}")
    expense = approval.get("expense")
    if expense:
        st.write(f"Department: {expense.get('department') or 'Unavailable'}")
        st.write(f"Category: {expense.get('expense_category') or 'Unavailable'}")
        st.write(f"Amount: {expense.get('currency') or ''} {expense.get('amount', 'Unavailable')}")
        if expense.get("description"):
            st.write(expense["description"])
        st.caption(f"Expense date: {expense.get('expense_date') or 'Unavailable'} · "
                   f"Submitted: {expense.get('submission_date') or 'Unavailable'}")
    else:
        st.info("Expense details are unavailable.")
    if approval.get("status") != "Pending":
        st.info("This approval is no longer pending.")
        return
    left, right = st.columns(2)
    if left.button("Approve"):
        st.session_state["approval_action"] = "approve"
    if right.button("Reject"):
        st.session_state["approval_action"] = "reject"
    if action := st.session_state.get("approval_action"):
        st.warning(f"Confirm you want to {action} this expense?")
        confirm, cancel = st.columns(2)
        if cancel.button("Cancel decision"):
            st.session_state.pop("approval_action", None)
            st.rerun()
        if confirm.button(f"Confirm {action}"):
            try:
                with st.spinner("Submitting decision…"):
                    result = client.post("/approvals/decision", headers=headers,
                                         json={"approval_id": approval_id, "decision": action})
                if (result.get("approval_id") != approval_id
                        or result.get("status") != {"approve": "Approved", "reject": "Rejected"}[action]):
                    raise ValueError("Invalid decision response")
                st.session_state.pop("approval_action", None)
                st.session_state["approval_notice"] = f"Approval {approval_id} · {result['status']}"
                st.session_state.pop("approval_selected", None)
                st.rerun()
            except APIClientError as exc:
                _show_error(exc)
            except (AttributeError, KeyError, TypeError, ValueError):
                st.error("Decision confirmation was unavailable. Refresh before retrying.")
