"""The execution lifecycle: every status change that is not made by the runner itself."""

import uuid
from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.engine.definition import find_problems
from app.errors import AppError, conflict, invalid
from app.models import (
    Agent,
    Approval,
    Document,
    Execution,
    ExecutionLog,
    ExecutionTask,
    Workflow,
    utcnow,
)
from app.services import queue
from app.services.events import audit, log_event
from app.services.usage import check_workspace_budget
from app.services.workflows import load_definition

FINISHED = ("COMPLETED", "FAILED", "CANCELLED")
MAX_RECOVERIES = 3


def start(
    db: Session, workflow: Workflow, user_id: uuid.UUID, idempotency_key: str
) -> tuple[Execution, bool]:
    """Create an execution once per idempotency key. Returns (execution, created)."""
    definition = load_definition(db, workflow)
    if problems := find_problems(definition):
        raise invalid("Fix the workflow before running it", [p.model_dump() for p in problems])
    if problem := check_workspace_budget(db, workflow.workspace_id):
        raise AppError(402, "budget_exceeded", problem)
    agents = db.scalars(select(Agent).where(Agent.workspace_id == workflow.workspace_id)).all()
    now = utcnow()
    # The unique key decides the winner, even between two simultaneous requests.
    created_id = db.scalar(
        insert(Execution)
        .values(
            id=uuid.uuid4(),
            created_at=now,
            updated_at=now,
            workspace_id=workflow.workspace_id,
            workflow_id=workflow.id,
            workflow_name=workflow.name,
            workflow_version=workflow.current_version,
            definition=definition.model_dump(),
            agents={
                a.type: {"instructions": a.instructions, "model": a.model, "tools": a.tools}
                for a in agents
            },
            status="QUEUED",
            idempotency_key=idempotency_key,
            active_seconds=0.0,
            created_by=user_id,
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "idempotency_key"])
        .returning(Execution.id)
    )
    if created_id is None:
        existing = db.scalar(
            select(Execution).where(
                Execution.workspace_id == workflow.workspace_id,
                Execution.idempotency_key == idempotency_key,
            )
        )
        assert existing is not None
        if existing.workflow_id != workflow.id:
            raise conflict("That idempotency key was used for another workflow")
        return existing, False
    log_event(db, created_id, "execution.queued", "The execution was queued")
    audit(db, workflow.workspace_id, user_id, "execution.started", workflow.name)
    db.commit()
    queue.run_execution(created_id)
    execution = db.get(Execution, created_id)
    assert execution is not None
    return execution, True


def _lock(db: Session, execution: Execution) -> None:
    db.refresh(execution, with_for_update=True)


def pause(db: Session, execution: Execution) -> None:
    _lock(db, execution)
    if execution.status == "RUNNING":
        execution.control = "pause"
        log_event(db, execution.id, "execution.pausing", "Pausing after the current steps")
    elif execution.status in ("QUEUED", "WAITING_FOR_APPROVAL"):
        execution.status = "PAUSED"
        log_event(db, execution.id, "execution.paused", "The execution is paused")
    else:
        raise conflict(f"An execution that is {execution.status} cannot be paused")
    db.commit()


def resume(db: Session, execution: Execution) -> None:
    _lock(db, execution)
    if execution.status == "RUNNING" and execution.control == "pause":
        execution.control = None
        log_event(db, execution.id, "execution.resumed", "The pause was withdrawn")
        db.commit()
        return
    if execution.status != "PAUSED":
        raise conflict(f"An execution that is {execution.status} cannot be resumed")
    execution.status = "QUEUED"
    log_event(db, execution.id, "execution.resumed", "The execution was resumed")
    db.commit()
    queue.run_execution(execution.id)


def cancel(db: Session, execution: Execution) -> None:
    _lock(db, execution)
    if execution.status in FINISHED:
        raise conflict(f"An execution that is {execution.status} cannot be cancelled")
    if execution.status == "RUNNING":
        execution.control = "cancel"
        log_event(db, execution.id, "execution.cancelling", "Cancelling after the current call")
    else:
        close_execution(db, execution, "CANCELLED", "Cancelled by a user")
    db.commit()


def retry(db: Session, execution: Execution) -> None:
    """Continue a failed execution. Finished steps keep their results and are not paid for twice."""
    _lock(db, execution)
    if execution.status != "FAILED":
        raise conflict("Only a failed execution can be retried")
    execution.status, execution.error, execution.finished_at = "QUEUED", None, None
    execution.active_seconds = 0.0
    log_event(db, execution.id, "execution.retried", "Retrying from the last checkpoint")
    db.commit()
    queue.run_execution(execution.id)


def close_execution(db: Session, execution: Execution, status: str, message: str) -> None:
    """End an execution early, leaving no step or approval looking active."""
    now = utcnow()
    execution.status, execution.control, execution.finished_at = status, None, now
    execution.error = message
    db.execute(
        update(ExecutionTask)
        .where(
            ExecutionTask.execution_id == execution.id,
            ExecutionTask.status.in_(["RUNNING", "WAITING"]),
        )
        .values(status="FAILED", error=message, finished_at=now)
    )
    if status == "CANCELLED":
        db.execute(
            update(Approval)
            .where(Approval.execution_id == execution.id, Approval.status == "PENDING")
            .values(status="EXPIRED", comment="The execution was cancelled", decided_at=now)
        )
    level = "error" if status == "FAILED" else "info"
    log_event(db, execution.id, f"execution.{status.lower()}", message, level=level)


def decide(
    db: Session, approval: Approval, user_id: uuid.UUID, approved: bool, comment: str | None
) -> None:
    # Lock order is always execution, then approval, so this cannot deadlock with the runner.
    execution = db.scalar(
        select(Execution).where(Execution.id == approval.execution_id).with_for_update()
    )
    assert execution is not None
    db.refresh(approval, with_for_update=True)
    if approval.status != "PENDING":
        raise conflict(f"This request is already {approval.status.lower()}")
    if approval.expires_at < utcnow():
        raise conflict("This request has expired")
    approval.status = "APPROVED" if approved else "REJECTED"
    approval.comment, approval.decided_by, approval.decided_at = comment, user_id, utcnow()
    log_event(
        db, execution.id, "approval.decided",
        f"{approval.title}: {approval.status.lower()}", approval.node_id,
    )  # fmt: skip
    audit(db, approval.workspace_id, user_id, f"approval.{approval.status.lower()}", approval.title)
    wake = _wake(execution)
    db.commit()
    if wake:
        queue.run_execution(execution.id)


def _wake(execution: Execution) -> bool:
    if execution.status != "WAITING_FOR_APPROVAL":
        return False  # paused, or the runner is about to notice the decision itself
    execution.status = "QUEUED"
    return True


def sweep(db: Session) -> list[uuid.UUID]:
    """Repair what crashes leave behind. Returns the executions to queue after commit."""
    now, wake = utcnow(), []

    dead = db.scalars(
        select(Execution)
        .where(Execution.status == "RUNNING", Execution.lease_expires_at < now)
        .with_for_update(skip_locked=True)
    ).all()
    for execution in dead:
        execution.lease_owner = execution.lease_expires_at = None
        recoveries = db.scalar(
            select(func.count())
            .select_from(ExecutionLog)
            .where(
                ExecutionLog.execution_id == execution.id,
                ExecutionLog.event == "execution.recovered",
            )
        )
        if recoveries >= MAX_RECOVERIES:  # it probably kills every worker that touches it
            close_execution(db, execution, "FAILED", "Workers stopped repeatedly during this run")
            continue
        execution.status = "QUEUED"
        log_event(
            db, execution.id, "execution.recovered",
            "A worker stopped unexpectedly; continuing from the last checkpoint", level="warning",
        )  # fmt: skip
        wake.append(execution.id)

    lost = db.scalars(
        select(Execution)
        .where(Execution.status == "QUEUED", Execution.updated_at < now - timedelta(minutes=2))
        .with_for_update(skip_locked=True)
    ).all()
    for execution in lost:
        execution.updated_at = now
        wake.append(execution.id)

    expired = db.scalars(
        select(Approval).where(Approval.status == "PENDING", Approval.expires_at < now)
    ).all()
    for approval in expired:
        execution = db.scalar(
            select(Execution)
            .where(Execution.id == approval.execution_id)
            .with_for_update(skip_locked=True)
        )
        if execution is None:
            continue
        db.refresh(approval, with_for_update=True)
        if approval.status != "PENDING":
            continue
        approval.status, approval.decided_at = "EXPIRED", now
        approval.comment = "Nobody decided in time"
        log_event(
            db, execution.id, "approval.expired", f"{approval.title}: expired",
            approval.node_id, "warning",
        )  # fmt: skip
        if _wake(execution):
            wake.append(execution.id)
    return wake


def stale_documents(db: Session) -> list[uuid.UUID]:
    documents = db.scalars(
        select(Document)
        .where(
            Document.status == "PROCESSING",
            Document.updated_at < utcnow() - timedelta(minutes=10),
        )
        .with_for_update(skip_locked=True)
    ).all()
    for document in documents:
        document.updated_at = utcnow()
    return [d.id for d in documents]
