"""Streamlit chat interface for the Acme workflow application."""

import streamlit as st

from app.frontend.api_client import API_BASE_URL, APIClient, APIClientError
from app.frontend.approvals_ui import show_approvals


def show_task_trace(client: APIClient, session_id: str, task_id: str, headers: dict[str, str]) -> None:
    try:
        task = client.get_task_details(session_id, task_id, headers=headers)
        status = task["status"].lower()
        labels = {"pending": "Pending", "running": "Running", "completed": "Completed",
                  "failed": "Failed", "blocked": "Blocked", "approval_pending": "Approval pending"}
        st.markdown(f"**Task `{task['task_id']}` · {labels.get(status, status.title())}**")
        if status in {"blocked", "approval_pending"}:
            st.info("Approval is blocking this task.")
        if task.get("error"):
            st.error(task["error"])
        steps = task.get("steps", [])
        done = sum(step.get("status", "").lower() == "completed" for step in steps)
        if steps:
            st.progress(done / len(steps), text=f"{done} of {len(steps)} steps completed")
        for index, step in enumerate(steps, 1):
            step_status = step.get("status", "unknown").lower()
            title = f"{index}. {step.get('description', 'Task step')} · {step_status.replace('_', ' ').title()} · {step.get('assigned_agent', 'Unassigned')}"
            with st.expander(title):
                if step.get("requires_approval"):
                    st.info(f"Approval required{': ' + step['expense_id'] if step.get('expense_id') else ''}")
                if step.get("output"):
                    st.write(step["output"])
                if step.get("error"):
                    st.error(step["error"])
    except APIClientError as exc:
        st.caption(f"Task details unavailable: {exc}")
    except (AttributeError, KeyError, TypeError, ValueError):
        st.caption("Task details are unavailable or returned in an unexpected format.")

st.set_page_config(page_title="Acme Workflow Assistant", page_icon="🏢", layout="centered")
st.title("Acme Workflow Assistant")
st.caption("Portfolio demonstration · simulated employee identity")

client = APIClient()
try:
    health = client.get("/health")
    st.success(f"API connected · {health['app_name']} {health['app_version']}")
    identities = client.get("/identity/simulated")["identities"]
    labels = {f"{item['employee_id']} · {item['role']} · {item.get('department') or 'No department'}": item
              for item in identities}
    selected_label = st.selectbox("Simulated employee", list(labels))
    identity = labels[selected_label]
    page = st.sidebar.radio("Navigation", ["Chat", "Approval Management"])
    if page == "Approval Management":
        show_approvals(client, identity["employee_id"])
        st.stop()
    if st.button("Start new session"):
        created = client.post("/sessions", json={"employee_id": identity["employee_id"]})
        st.session_state["chat_identity"] = identity["employee_id"]
        st.session_state["chat_session"] = created["session_id"]
        st.session_state.pop("chat_history", None)
        st.rerun()

    session_id = st.session_state.get("chat_session")
    active_identity = st.session_state.get("chat_identity")
    if session_id and active_identity == identity["employee_id"]:
        st.markdown(f"**Session:** `{session_id}`")
        headers = {"X-Simulated-Employee-ID": identity["employee_id"]}
        history_key = (identity["employee_id"], session_id)
        if st.session_state.get("history_key") != history_key:
            st.session_state["history_key"] = history_key
            st.session_state.pop("chat_history", None)
        try:
            history = client.get(f"/sessions/{session_id}/history", headers=headers)
            st.session_state["chat_history"] = history["turns"]
        except APIClientError as exc:
            st.error(f"Could not load conversation history: {exc}")
            st.session_state["chat_history"] = []

        for turn in st.session_state.get("chat_history", []):
            with st.chat_message("user"):
                st.markdown(turn["user_message"])
            if turn.get("assistant_message"):
                with st.chat_message("assistant"):
                    st.markdown(turn["assistant_message"])
                    if turn["status"] == "approval_pending":
                        st.info("This workflow is waiting for approval.")
                    elif turn["status"] == "partial_failure":
                        st.warning("Some requested work could not be completed.")
                if turn.get("task_id"):
                    show_task_trace(client, session_id, turn["task_id"], headers)
        if prompt := st.chat_input("Ask Acme Workflow Assistant"):
            with st.chat_message("user"):
                st.markdown(prompt)
            with st.chat_message("assistant"):
                with st.spinner("Working on your request…"):
                    try:
                        answer = client.post(
                            f"/sessions/{session_id}/messages",
                            json={"message": prompt}, headers=headers,
                        )
                        st.markdown(answer["response"])
                        if answer["status"] == "approval_pending":
                            st.info("This workflow is waiting for approval.")
                        elif answer["status"] == "partial_failure":
                            st.warning("Some requested work could not be completed.")
                        if answer.get("task_id"):
                            show_task_trace(client, session_id, answer["task_id"], headers)
                        st.session_state["chat_history"] = client.get(
                            f"/sessions/{session_id}/history", headers=headers
                        )["turns"]
                        st.rerun()
                    except APIClientError as exc:
                        st.error(f"Message submission failed: {exc}")
    elif session_id:
        st.info("Start a new session for the selected identity.")
    else:
        st.info("Select an employee and start a session to begin chatting.")
except APIClientError as exc:
    st.error(str(exc))
    st.caption(f"Configured API: {API_BASE_URL}")
finally:
    client.close()
