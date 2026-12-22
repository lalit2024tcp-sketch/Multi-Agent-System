"""Functional regression for passing completed step results to dependent steps."""

import asyncio
import shutil
from types import SimpleNamespace
from urllib.parse import quote

from app.agents import supervisor
from app.database import connection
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
