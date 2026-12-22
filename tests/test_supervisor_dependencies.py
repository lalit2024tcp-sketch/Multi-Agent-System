"""Functional regression for passing completed step results to dependent steps."""

import asyncio
import shutil
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from app.agents import supervisor
from app.database import connection
from app.repositories.conversations import create_turn, link_task
from app.repositories.tasks import save_task_plan, update_step_status, update_task_status
from app.schemas.intent import StructuredIntent
from app.schemas.task_plan import TaskPlan, TaskPlanStep
from app.services.identity_resolution import resolve_simulated_identity


def test_dependent_step_receives_previous_result(tmp_path, monkeypatch):
    database = tmp_path / "app.db"
    shutil.copy2("database/app.db", database)
    monkeypatch.setattr(connection, "get_settings", lambda: SimpleNamespace(
        database_url="sqlite:///" + quote(database.as_posix(), safe="/:")
    ))
    identity = resolve_simulated_identity("EMP-1037")
    intent = StructuredIntent(
        primary_intent="general", domains=["general"], complexity="moderate",
        requires_decomposition=True, requires_clarification=False,
        confidence=1, classification_summary="Two calculation steps",
    )
    plan = TaskPlan(task_id="task-test", description="Calculate", steps=[
        TaskPlanStep(step_id="one", description="First", assigned_agent="general_assistant_agent",
                     expected_output="First result"),
        TaskPlanStep(step_id="two", description="Second", assigned_agent="general_assistant_agent",
                     expected_output="Second result", depends_on=["one"]),
    ])

    async def analyze(self, request, context):
        return intent

    async def create_plan(*args):
        return plan

    tasks = []

    async def invoke(agent, task, *args):
        tasks.append(task)
        return "42" if len(tasks) == 1 else "84"

    async def synthesize(**kwargs):
        return SimpleNamespace(text="84")

    monkeypatch.setattr(supervisor.IntentAnalyzer, "analyze", analyze)
    monkeypatch.setattr(supervisor, "_create_task_plan", create_plan)
    monkeypatch.setattr(supervisor, "_invoke_specialist", invoke)
    monkeypatch.setattr(supervisor.genai, "Client", lambda: SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=synthesize))
    ))
    result = asyncio.run(supervisor.handle_request("Calculate", identity, "session-test"))
    assert result.success
    assert "one: 42" in tasks[1]


@pytest.fixture
def dependency_workflow(tmp_path, monkeypatch):
    database = tmp_path / "app.db"
    shutil.copy2("database/app.db", database)
    monkeypatch.setattr(connection, "get_settings", lambda: SimpleNamespace(
        database_url="sqlite:///" + quote(database.as_posix(), safe="/:")
    ))
    identity = resolve_simulated_identity("EMP-1037")
    tasks = []
    intent = StructuredIntent(
        primary_intent="general", domains=["general"], complexity="moderate",
        requires_decomposition=True, requires_clarification=False,
        confidence=1, classification_summary="Calculate dependent results",
    )

    async def analyze(self, request, context):
        return intent

    async def invoke(agent, task, *args):
        tasks.append(task)
        return f"result-{len(tasks)}"

    async def synthesize(**kwargs):
        return SimpleNamespace(text="Done")

    monkeypatch.setattr(supervisor.IntentAnalyzer, "analyze", analyze)
    monkeypatch.setattr(supervisor, "_invoke_specialist", invoke)
    monkeypatch.setattr(supervisor.genai, "Client", lambda: SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=synthesize))
    ))
    return identity, tasks


def test_resume_passes_persisted_prerequisite(dependency_workflow):
    identity, tasks = dependency_workflow
    session_id = "session-resume"
    plan = TaskPlan(task_id="task-resume", description="Calculate", steps=[
        TaskPlanStep(step_id="one", description="First", assigned_agent="general_assistant_agent",
                     expected_output="First result"),
        TaskPlanStep(step_id="two", description="Second", assigned_agent="general_assistant_agent",
                     expected_output="Second result", depends_on=["one"]),
    ])
    turn_id = create_turn(identity.employee_id, session_id, "Calculate")
    with connection.database_transaction() as db:
        save_task_plan(identity.employee_id, session_id, plan, "Calculate", connection=db)
        link_task(db, identity.employee_id, session_id, turn_id, plan.task_id)
    update_step_status(identity.employee_id, session_id, plan.task_id, "one",
                       "completed", output="persisted-first-result")
    update_task_status(identity.employee_id, session_id, plan.task_id, "running")

    result = asyncio.run(supervisor.handle_request("Calculate", identity, session_id, plan.task_id))
    assert result.success
    assert len(tasks) == 1
    assert "one: persisted-first-result" in tasks[0]


def test_dependent_step_receives_multiple_prerequisites(dependency_workflow, monkeypatch):
    identity, tasks = dependency_workflow
    plan = TaskPlan(task_id="task-multiple", description="Calculate", steps=[
        TaskPlanStep(step_id="one", description="First", assigned_agent="general_assistant_agent",
                     expected_output="First result"),
        TaskPlanStep(step_id="two", description="Second", assigned_agent="general_assistant_agent",
                     expected_output="Second result"),
        TaskPlanStep(step_id="three", description="Combine", assigned_agent="general_assistant_agent",
                     expected_output="Combined result", depends_on=["one", "two"]),
    ])

    async def create_plan(*args):
        return plan

    monkeypatch.setattr(supervisor, "_create_task_plan", create_plan)
    result = asyncio.run(supervisor.handle_request("Calculate", identity, "session-multiple"))
    assert result.success
    assert len(tasks) == 3
    assert "one: result-1" in tasks[2]
    assert "two: result-2" in tasks[2]
