"""People stay in control of side effects."""

from datetime import timedelta

import pytest
from sqlalchemy import update

from app.db import session_scope
from app.engine import graph
from app.models import Approval, utcnow
from app.services import executions
from app.services.mail import NotSent
from tests.conftest import Api, Outbox, ScriptedLLM, email_flow, flow, node


def test_email_waits_for_approval_and_sends_exactly_what_was_shown(
    api: Api, outbox: Outbox, sent: list, llm: ScriptedLLM
) -> None:
    execution_id = api.run(email_flow())
    outbox.work()
    assert api.execution(execution_id)["status"] == "WAITING_FOR_APPROVAL" and sent == []
    shown = api.ws("GET", "/approvals?pending=true", 200).json()["items"][0]["payload"]

    points = [line for line in shown["body"].splitlines() if line.startswith("- ")]
    assert points and len(points) == len(set(points)), "the email must not repeat itself"

    assert api.approve(comment="Looks good").status_code == 204
    outbox.work()
    done = api.execution(execution_id)
    assert done["status"] == "COMPLETED"
    assert sent == [("sam@example.com", shown["subject"], shown["body"])]
    assert llm.count("email") == 1, "resuming must not write a different email"
    assert done["approvals"][0]["comment"] == "Looks good"


def test_rejected_email_is_never_sent(api: Api, outbox: Outbox, sent: list) -> None:
    execution_id = api.run(email_flow())
    outbox.work()
    api.approve("reject", "Wrong tone")
    outbox.work()
    assert api.execution(execution_id)["status"] == "COMPLETED" and sent == []


def test_a_decision_is_final(api: Api, outbox: Outbox, sent: list) -> None:
    api.run(email_flow())
    outbox.work()
    item = api.ws("GET", "/approvals", 200).json()["items"][0]
    api.ws("POST", f"/approvals/{item['id']}/approve", 204, json={})
    api.ws("POST", f"/approvals/{item['id']}/reject", 409, json={})
    outbox.work()
    assert len(sent) == 1


def test_approval_gate_controls_what_follows(api: Api, outbox: Outbox) -> None:
    definition = flow(
        node("facts", "research"),
        node("gate", "approval", ["facts"]),
        node("yes", "analysis", ["gate"]),
        node("no", "analysis", ["gate"], when="rejected"),
    )
    for decision, ran, skipped in (("approve", "yes", "no"), ("reject", "no", "yes")):
        execution_id = api.run(definition)
        outbox.work()
        api.approve(decision)
        outbox.work()
        status = {t["node_id"]: t["status"] for t in api.execution(execution_id)["tasks"]}
        assert status[ran] == "COMPLETED" and status[skipped] == "SKIPPED"


def test_unanswered_approval_expires_as_a_rejection(api: Api, outbox: Outbox, sent: list) -> None:
    execution_id = api.run(email_flow())
    outbox.work()
    with session_scope() as db:
        db.execute(update(Approval).values(expires_at=utcnow() - timedelta(minutes=1)))
    with session_scope() as db:
        outbox.executions += executions.sweep(db)
    outbox.work()
    done = api.execution(execution_id)
    assert done["approvals"][0]["status"] == "EXPIRED"
    assert done["status"] == "COMPLETED" and sent == []


def test_failed_delivery_can_be_retried_without_asking_again(
    api: Api, outbox: Outbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_: str) -> None:
        raise NotSent("Could not connect to the mail server")

    monkeypatch.setattr(graph, "send_email", down)
    execution_id = api.run(email_flow())
    outbox.work()
    api.approve()
    outbox.work()
    assert api.execution(execution_id)["status"] == "FAILED"

    sent: list = []
    monkeypatch.setattr(graph, "send_email", lambda *a: sent.append(a))
    api.ws("POST", f"/executions/{execution_id}/retry", 200)
    outbox.work()
    assert api.execution(execution_id)["status"] == "COMPLETED" and len(sent) == 1


def test_unclear_delivery_is_not_repeated(
    api: Api, outbox: Outbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list = []

    def dropped(*args: str) -> None:
        attempts.append(args)
        raise ConnectionResetError  # the server may or may not have accepted the message

    monkeypatch.setattr(graph, "send_email", dropped)
    execution_id = api.run(email_flow())
    outbox.work()
    api.approve()
    outbox.work()
    api.ws("POST", f"/executions/{execution_id}/retry", 200)
    outbox.work()
    done = api.execution(execution_id)
    assert done["status"] == "FAILED" and "Check whether the email arrived" in done["error"]
    assert len(attempts) == 1


def test_pausing_while_waiting_keeps_the_request_open(api: Api, outbox: Outbox, sent: list) -> None:
    execution_id = api.run(email_flow())
    outbox.work()
    api.ws("POST", f"/executions/{execution_id}/pause", 200)
    assert api.approve().status_code == 204
    assert outbox.executions == [], "a paused execution must not start by itself"
    api.ws("POST", f"/executions/{execution_id}/resume", 200)
    outbox.work()
    assert api.execution(execution_id)["status"] == "COMPLETED" and len(sent) == 1


def test_resuming_with_no_decision_yet_waits_again(api: Api, outbox: Outbox, sent: list) -> None:
    execution_id = api.run(email_flow())
    outbox.work()
    for _ in range(2):
        api.ws("POST", f"/executions/{execution_id}/pause", 200)
        api.ws("POST", f"/executions/{execution_id}/resume", 200)
        outbox.work()
        assert api.execution(execution_id)["status"] == "WAITING_FOR_APPROVAL"
    api.approve()
    outbox.work()
    assert len(sent) == 1


def test_cancelling_closes_the_request(api: Api, outbox: Outbox, sent: list) -> None:
    execution_id = api.run(email_flow())
    outbox.work()
    api.ws("POST", f"/executions/{execution_id}/cancel", 200)
    assert api.ws("GET", "/approvals?pending=true", 200).json()["total"] == 0
    assert api.execution(execution_id)["status"] == "CANCELLED" and sent == []
