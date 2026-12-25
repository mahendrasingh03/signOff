"""Orchestration: order, parallelism, corrections, retries, recovery and limits."""

import json
import threading
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.db import session_scope
from app.engine import graph, runner
from app.engine.definition import WorkflowDefinition
from app.engine.llm import LLMError
from app.models import Execution, ExecutionLog, utcnow
from app.services import executions
from tests.conftest import Api, Outbox, ScriptedLLM, flow, node, report_flow


def tasks(execution: dict) -> dict[tuple[str, int], str]:
    return {(t["node_id"], t["revision"]): t["status"] for t in execution["tasks"]}


def test_full_run_produces_a_cited_report_and_pdf(api: Api, outbox: Outbox) -> None:
    execution_id = api.run(report_flow())
    assert api.execution(execution_id)["status"] == "QUEUED"
    outbox.work()

    done = api.execution(execution_id)
    assert done["status"] == "COMPLETED", done["error"]
    assert done["review_outcome"] == "approved"
    assert "[1]" in done["result"] and "## Sources" in done["result"]
    assert "https://example.com/tea" in done["result"]
    assert "[S1." not in done["result"], "internal source ids must not reach the reader"
    assert {c["tool"] for c in done["tool_calls"]} == {"web_search", "read_url"}
    assert sum(u["input_tokens"] for u in done["usage"]) > 0

    pdf = api.ws("GET", f"/executions/{execution_id}/report.pdf", 200)
    assert pdf.content.startswith(b"%PDF-")


def test_independent_steps_run_at_the_same_time(api: Api, outbox: Outbox, llm: ScriptedLLM) -> None:
    # Each research step waits here for the other. If they ran in turn, this would time out.
    barrier = threading.Barrier(2, timeout=10)
    llm.hooks["research_notes"] = lambda _: (barrier.wait(), None)[1]
    execution_id = api.run(report_flow())
    outbox.work()
    assert api.execution(execution_id)["status"] == "COMPLETED"


def test_rejected_review_sends_the_report_back_with_feedback(
    api: Api, outbox: Outbox, llm: ScriptedLLM
) -> None:
    verdicts = iter([{"approved": False, "issues": ["Explain caffeine better"]},
                     {"approved": True, "issues": []}])  # fmt: skip
    llm.hooks["review"] = lambda _: json.dumps(next(verdicts))
    execution_id = api.run(report_flow(max_revisions=2))
    outbox.work()

    done = api.execution(execution_id)
    assert done["status"] == "COMPLETED" and done["review_outcome"] == "approved"
    assert tasks(done)["report", 1] == "COMPLETED"
    assert llm.count("report") == 2 and llm.count("analysis") == 1, "only the report is redone"
    second = [c for c in llm.calls if c.purpose == "report"][1]
    assert "Explain caffeine better" in second.messages[1]["content"]


def test_corrections_are_bounded(api: Api, outbox: Outbox, llm: ScriptedLLM) -> None:
    llm.hooks["review"] = lambda _: '{"approved": false, "issues": ["Never good enough"]}'
    execution_id = api.run(report_flow(max_revisions=2))
    outbox.work()
    done = api.execution(execution_id)
    assert done["status"] == "COMPLETED" and done["review_outcome"] == "rejected"
    assert llm.count("report") == 3


def test_reviewer_catches_invented_citations_without_a_model(
    api: Api, outbox: Outbox, llm: ScriptedLLM
) -> None:
    llm.hooks["report"] = lambda _: "Tea is popular all over the world. " * 10 + "[S9.9]"
    execution_id = api.run(report_flow(max_revisions=0))
    outbox.work()
    done = api.execution(execution_id)
    assert done["review_outcome"] == "rejected", "the model approved, but the code check must not"
    review = next(t for t in done["tasks"] if t["type"] == "review")
    assert "S9.9" in review["text"]


def test_conditional_branches(api: Api, outbox: Outbox, llm: ScriptedLLM) -> None:
    llm.hooks["review"] = lambda _: '{"approved": false, "issues": ["No"]}'
    execution_id = api.run(
        flow(
            node("facts", "research"),
            node("report", "report", ["facts"]),
            node("check", "review", ["report"]),
            node("good", "analysis", ["check"], when="approved"),
            node("after_good", "analysis", ["good"]),
            node("bad", "analysis", ["check"], when="rejected"),
            max_revisions=1,
        )
    )
    outbox.work()
    done = tasks(api.execution(execution_id))
    assert done["good", 0] == done["after_good", 0] == "SKIPPED"
    assert done["bad", 0] == "COMPLETED"


def test_failed_step_is_retried(api: Api, outbox: Outbox, llm: ScriptedLLM) -> None:
    failures = iter([LLMError("Busy"), LLMError("Busy")])

    def flaky(_: object) -> None:
        if error := next(failures, None):
            raise error

    llm.hooks["analysis"] = flaky
    execution_id = api.run(report_flow())
    outbox.work()
    done = api.execution(execution_id)
    assert done["status"] == "COMPLETED"
    assert next(t for t in done["tasks"] if t["node_id"] == "compare")["attempts"] == 3


def test_permanent_errors_fail_at_once_and_retry_keeps_finished_work(
    api: Api, outbox: Outbox, llm: ScriptedLLM
) -> None:
    def refuse(_: object) -> None:
        raise LLMError("The model provider answered HTTP 401", retryable=False)

    llm.hooks["analysis"] = refuse
    execution_id = api.run(report_flow())
    outbox.work()
    failed = api.execution(execution_id)
    assert failed["status"] == "FAILED" and "401" in failed["error"]
    assert llm.count("analysis") == 1

    del llm.hooks["analysis"]
    before = llm.count("research_notes")
    api.ws("POST", f"/executions/{execution_id}/retry", 200)
    outbox.work()
    assert api.execution(execution_id)["status"] == "COMPLETED"
    assert llm.count("research_notes") == before, "finished research must not be paid for again"


class WorkerDied(BaseException):
    """Stands for a killed process: nothing gets the chance to clean up."""


def test_recovery_after_a_worker_dies(
    api: Api, outbox: Outbox, llm: ScriptedLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    def die(_: object) -> None:
        raise WorkerDied

    llm.hooks["report"] = die
    execution_id = api.run(report_flow())
    with pytest.raises(WorkerDied):
        outbox.work()
    assert api.execution(execution_id)["status"] == "RUNNING"

    with session_scope() as db:
        assert executions.sweep(db) == [], "a live lease must be respected"
        db.execute(update(Execution).values(lease_expires_at=utcnow() - timedelta(seconds=1)))
    with session_scope() as db:
        recovered = executions.sweep(db)
    assert [str(i) for i in recovered] == [execution_id]

    del llm.hooks["report"]
    runner.run_execution(recovered[0])
    done = api.execution(execution_id)
    assert done["status"] == "COMPLETED"
    assert llm.count("research_notes") == 2 and llm.count("analysis") == 1, "resumed, not restarted"


def test_repeated_crashes_stop_after_a_limit(api: Api, outbox: Outbox) -> None:
    execution_id = api.run(report_flow())
    for _ in range(executions.MAX_RECOVERIES + 1):
        with session_scope() as db:
            db.execute(
                update(Execution).values(
                    status="RUNNING", lease_expires_at=utcnow() - timedelta(seconds=1)
                )
            )
        with session_scope() as db:
            executions.sweep(db)
    assert api.execution(execution_id)["status"] == "FAILED"


def test_only_one_worker_can_run_an_execution(api: Api, llm: ScriptedLLM) -> None:
    execution_id = uuid.UUID(api.run(report_flow()))
    results: list[bool] = []
    workers = [
        threading.Thread(target=lambda: results.append(runner.run_execution(execution_id)))
        for _ in range(4)
    ]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    assert sorted(results) == [False, False, False, True]
    assert llm.count("report") == 1


def test_a_worker_that_lost_its_lease_cannot_write(
    api: Api, outbox: Outbox, llm: ScriptedLLM
) -> None:
    def steal(_: object) -> None:
        with session_scope() as db:
            db.execute(update(Execution).values(lease_owner="someone-else"))

    llm.hooks["review"] = steal
    execution_id = api.run(report_flow())
    outbox.work()
    still = api.execution(execution_id)
    assert still["status"] == "RUNNING" and still["result"] is None


def test_pause_and_resume(api: Api, outbox: Outbox, llm: ScriptedLLM) -> None:
    execution_id = api.run(report_flow())
    llm.hooks["analysis"] = lambda _: (
        api.ws("POST", f"/executions/{execution_id}/pause", 200),
        None,
    )[1]
    outbox.work()
    paused = api.execution(execution_id)
    assert paused["status"] == "PAUSED"
    assert tasks(paused)["compare", 0] == "COMPLETED" and ("report", 0) not in tasks(paused)

    api.ws("POST", f"/executions/{execution_id}/resume", 200)
    outbox.work()
    assert api.execution(execution_id)["status"] == "COMPLETED"
    assert llm.count("analysis") == 1


def test_cancel_while_running(api: Api, outbox: Outbox, llm: ScriptedLLM) -> None:
    execution_id = api.run(report_flow())
    llm.hooks["analysis"] = lambda _: (
        api.ws("POST", f"/executions/{execution_id}/cancel", 200),
        None,
    )[1]
    outbox.work()
    done = api.execution(execution_id)
    assert done["status"] == "CANCELLED" and llm.count("report") == 0
    assert api.ws("POST", f"/executions/{execution_id}/cancel").status_code == 409


def test_token_limit_stops_the_run(api: Api, outbox: Outbox, llm: ScriptedLLM) -> None:
    llm.hooks["analysis"] = lambda _: None
    execution_id = api.run(report_flow(max_tokens=1000))
    outbox.work()
    done = api.execution(execution_id)
    assert done["status"] == "FAILED" and "limit of 1,000 tokens" in done["error"]


def test_time_limit_stops_the_run(
    api: Api, outbox: Outbox, llm: ScriptedLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = graph.time.monotonic
    skew = [0.0]
    monkeypatch.setattr(graph.time, "monotonic", lambda: clock() + skew[0])
    llm.hooks["analysis"] = lambda _: skew.__setitem__(0, 5000.0)
    execution_id = api.run(report_flow(timeout_seconds=60))
    outbox.work()
    assert "time limit" in api.execution(execution_id)["error"]


def test_idempotency_key_prevents_a_second_run(api: Api, outbox: Outbox) -> None:
    body = {"name": "Once", "definition": report_flow()}
    workflow = api.ws("POST", "/workflows", 201, json=body).json()
    path, headers = f"/workflows/{workflow['id']}/execute", {"Idempotency-Key": "click-0001"}
    first = api.ws("POST", path, 202, headers=headers).json()
    second = api.ws("POST", path, 200, headers=headers).json()
    assert first["id"] == second["id"] and len(outbox.executions) == 1


def test_running_execution_ignores_later_edits(api: Api, outbox: Outbox) -> None:
    body = {"name": "Pinned", "definition": report_flow()}
    workflow = api.ws("POST", "/workflows", 201, json=body).json()
    started = api.ws("POST", f"/workflows/{workflow['id']}/execute", 202).json()
    api.ws("PATCH", f"/workflows/{workflow['id']}", 200,
           json={"definition": flow(node("facts", "research"))})  # fmt: skip
    outbox.work()
    done = api.execution(started["id"])
    assert done["workflow_version"] == 1 and len(done["tasks"]) == 5


def test_finished_runs_are_remembered(api: Api, outbox: Outbox, llm: ScriptedLLM) -> None:
    api.run(report_flow())
    outbox.work()
    assert api.ws("GET", "/knowledge/memories", 200).json()["total"] == 1
    api.run(report_flow())
    outbox.work()
    latest = [c for c in llm.calls if c.purpose == "analysis"][-1]
    assert "Notes from earlier work" in latest.messages[1]["content"]


def test_stream_replays_only_missed_events(api: Api, outbox: Outbox) -> None:
    execution_id = api.run(report_flow())
    outbox.work()
    with session_scope() as db:
        ids = db.scalars(select(ExecutionLog.id).order_by(ExecutionLog.id)).all()
    path = f"/executions/{execution_id}/stream"
    full = api.ws("GET", path, 200).text
    assert full.count("event: log") == len(ids) and "event: end" in full
    rest = api.ws("GET", path, 200, headers={"Last-Event-ID": str(ids[-3])}).text
    assert rest.count("event: log") == 2


def test_scheduler_redoes_everything_built_on_a_rejected_step() -> None:
    definition = WorkflowDefinition.model_validate(
        flow(
            node("facts", "research"),
            node("report", "report", ["facts"]),
            node("check", "review", ["report"]),
            node("extra", "analysis", ["report"]),
        )
    )
    done = {"status": "COMPLETED", "text": "x", "sources": []}
    state = {
        "results": {"facts": done, "report": done, "extra": done,
                    "check": {**done, "outcome": "rejected"}},
        "revisions": {}, "feedback": {}, "ready": [],
    }  # fmt: skip
    plan = graph.next_steps(definition, state)  # type: ignore[arg-type]
    assert plan["ready"] == ["report"]
    assert {k for k, v in plan["results"].items() if v is None} == {"report", "check", "extra"}
    assert plan["revisions"] == {"report": 1, "check": 1, "extra": 1}
