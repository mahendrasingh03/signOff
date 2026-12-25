"""Claims an execution, runs its graph until it ends or needs a person, and saves the result.

Celery may deliver a message twice, and a worker can die at any point. Safety therefore comes
from a lease in PostgreSQL: a worker must hold it to run, must keep renewing it, and stops as
soon as it is lost.
"""

import logging
import threading
import time
import uuid
from contextlib import suppress
from datetime import timedelta
from typing import Any

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from sqlalchemy import or_, select, update

from app.config import get_settings
from app.db import session_scope
from app.engine.citations import number_citations
from app.engine.definition import WorkflowDefinition
from app.engine.graph import (
    INITIAL_STATE,
    Cancelled,
    LeaseLost,
    RunContext,
    RunFailed,
    build_graph,
)
from app.logs import execution_id as execution_id_var
from app.models import Approval, Execution, ExecutionTask, StoredFile, utcnow
from app.services import queue
from app.services.events import log_event
from app.services.knowledge import remember
from app.services.pdf import render_pdf

logger = logging.getLogger("signoff.runner")


def checkpointer() -> Any:
    """A context manager. LangGraph keeps its own tables next to ours."""
    return PostgresSaver.from_conn_string(
        get_settings().database_url.replace("postgresql+psycopg://", "postgresql://")
    )


def run_execution(execution_id: uuid.UUID) -> bool:
    """Run one execution. Returns False if another worker has it or there is nothing to do."""
    owner = str(uuid.uuid4())
    execution = _claim(execution_id, owner)
    if execution is None:
        return False
    execution_id_var.set(str(execution_id))
    definition = WorkflowDefinition.model_validate(execution.definition)
    started = time.monotonic()
    ctx = RunContext(
        execution_id=execution_id,
        workspace_id=execution.workspace_id,
        definition=definition,
        agents=execution.agents,
        # Time spent waiting for people or in the queue does not count against the limit.
        deadline=started + definition.limits.timeout_seconds - execution.active_seconds,
    )
    stop = threading.Event()
    heartbeat = threading.Thread(target=_keep_lease, args=(ctx, owner, stop), daemon=True)
    heartbeat.start()
    try:
        with checkpointer() as saver:
            interrupted_by, state = _run_graph(ctx, saver)
            elapsed = time.monotonic() - started
            if interrupted_by == "pause":
                _park(ctx, owner, "PAUSED", elapsed)
            elif interrupted_by == "approval":
                _park(ctx, owner, "WAITING_FOR_APPROVAL", elapsed)
            else:
                _complete(ctx, owner, state, elapsed)
                saver.delete_thread(str(execution_id))
    except LeaseLost:
        logger.warning("Stopped: another worker owns this execution now")
    except Cancelled as error:
        _end(ctx, owner, "CANCELLED", str(error), time.monotonic() - started)
    except RunFailed as error:
        _end(ctx, owner, "FAILED", str(error), time.monotonic() - started)
    except Exception as error:
        logger.exception("The execution failed unexpectedly")
        message = f"Unexpected error ({type(error).__name__})"
        _end(ctx, owner, "FAILED", message, time.monotonic() - started)
    finally:
        stop.set()
        heartbeat.join()
        execution_id_var.set(None)
    return True


def _run_graph(ctx: RunContext, saver: Any) -> tuple[str | None, dict[str, Any]]:
    graph = build_graph(ctx, saver)
    limits, count = ctx.definition.limits, len(ctx.definition.nodes)
    config = {
        "configurable": {"thread_id": str(ctx.execution_id)},
        "max_concurrency": get_settings().max_parallel_nodes,
        # The scheduler already bounds the work. This stops a scheduler bug from looping forever.
        "recursion_limit": 2 * count * (limits.max_revisions + 2) + 10,
    }
    before = graph.get_state(config)
    if before.created_at is None:
        graph.invoke(INITIAL_STATE, config, durability="sync")
    elif any(task.interrupts for task in before.tasks):
        graph.invoke(Command(resume=True), config, durability="sync")
    elif before.next:  # a crash or failure: continue from the last checkpoint
        graph.invoke(None, config, durability="sync")
    after = graph.get_state(config)
    for task in after.tasks:
        for item in task.interrupts:
            return item.value["kind"], after.values
    return None, after.values


# --- Lease --------------------------------------------------------------------------------


def _claim(execution_id: uuid.UUID, owner: str) -> Execution | None:
    now = utcnow()
    with session_scope() as db:
        claimed = db.execute(
            update(Execution)
            .where(
                Execution.id == execution_id,
                Execution.status == "QUEUED",
                or_(Execution.lease_expires_at.is_(None), Execution.lease_expires_at < now),
            )
            .values(
                status="RUNNING",
                lease_owner=owner,
                lease_expires_at=now + timedelta(seconds=get_settings().lease_seconds),
                updated_at=now,
            )
        )
        if claimed.rowcount != 1:
            return None
        execution = db.get(Execution, execution_id)
        assert execution is not None
        resumed = execution.started_at is not None
        execution.started_at = execution.started_at or now
        log_event(
            db, execution_id, "execution.running",
            "A worker continued the execution" if resumed else "A worker started the execution",
        )  # fmt: skip
        return execution


def _keep_lease(ctx: RunContext, owner: str, stop: threading.Event) -> None:
    seconds = get_settings().lease_seconds
    expires = time.monotonic() + seconds
    while not stop.wait(seconds / 4):
        try:
            with session_scope() as db:
                renewed = db.execute(
                    update(Execution)
                    .where(Execution.id == ctx.execution_id, Execution.lease_owner == owner)
                    .values(lease_expires_at=utcnow() + timedelta(seconds=seconds))
                )
            if renewed.rowcount != 1:
                ctx.lease_lost.set()
                return
            expires = time.monotonic() + seconds
        except Exception:
            logger.exception("Could not renew the lease")
            if time.monotonic() > expires:
                ctx.lease_lost.set()
                return


def _owned(db: Any, ctx: RunContext, owner: str) -> Execution:
    """Lock the execution for a final write, refusing if someone else has taken it over."""
    execution = db.scalar(
        select(Execution).where(Execution.id == ctx.execution_id).with_for_update()
    )
    if execution is None or execution.lease_owner != owner:
        raise LeaseLost("The worker lost its claim on this execution")
    return execution


def _release(execution: Execution, elapsed: float) -> None:
    execution.lease_owner = execution.lease_expires_at = None
    execution.active_seconds += elapsed


# --- Outcomes -----------------------------------------------------------------------------


def _park(ctx: RunContext, owner: str, status: str, elapsed: float) -> None:
    from app.services.executions import close_execution

    requeue = False
    with session_scope() as db:
        execution = _owned(db, ctx, owner)
        _release(execution, elapsed)
        if execution.control == "cancel":  # arrived after the graph had already stopped
            close_execution(db, execution, "CANCELLED", "Cancelled by a user")
            return
        if status == "PAUSED" or execution.control == "pause":
            execution.status, execution.control = "PAUSED", None
            log_event(db, execution.id, "execution.paused", "The execution is paused")
            return
        # A decision made while the graph was still shutting down would otherwise be missed.
        waiting = db.scalar(
            select(Approval.id).where(
                Approval.execution_id == execution.id, Approval.status == "PENDING"
            )
        )
        requeue = waiting is None
        execution.status = "QUEUED" if requeue else status
        if not requeue:
            log_event(db, execution.id, "execution.waiting", "Waiting for a decision")
    if requeue:
        queue.run_execution(ctx.execution_id)


def _end(ctx: RunContext, owner: str, status: str, message: str, elapsed: float) -> None:
    from app.services.executions import close_execution

    with suppress(LeaseLost), session_scope() as db:
        execution = _owned(db, ctx, owner)
        _release(execution, elapsed)
        close_execution(db, execution, status, message)


def _complete(ctx: RunContext, owner: str, state: dict[str, Any], elapsed: float) -> None:
    results, definition = state["results"], ctx.definition
    finished = [n for n in map(definition.node, definition.order())
                if results.get(n.id, {}).get("status") == "COMPLETED"]  # fmt: skip
    written = [n for n in finished if n.type == "report"] or [
        n for n in finished if n.type in ("research", "analysis")
    ]
    reviews = [results[n.id]["outcome"] for n in finished if n.type == "review"]
    with session_scope() as db:
        execution = _owned(db, ctx, owner)
        _release(execution, elapsed)
        for node in definition.nodes:
            if results.get(node.id, {}).get("status") == "SKIPPED":
                db.add(
                    ExecutionTask(
                        execution_id=execution.id, node_id=node.id,
                        revision=state["revisions"].get(node.id, 0), type=node.type,
                        name=node.name, status="SKIPPED", finished_at=utcnow(),
                    )
                )  # fmt: skip
        if written:
            sources = [s for r in results.values() for s in r.get("sources", [])]
            text = number_citations(results[written[-1].id]["text"], sources)
            pdf = render_pdf(text, execution.workflow_name)
            file = StoredFile(
                workspace_id=ctx.workspace_id, name=f"{execution.workflow_name[:80]}.pdf",
                content_type="application/pdf", size=len(pdf), content=pdf,
            )  # fmt: skip
            db.add(file)
            db.flush()
            execution.result, execution.report_file_id = text, file.id
            if "rejected" not in reviews:  # only checked work is worth remembering
                note = f"Earlier run “{definition.goal[:300]}” concluded:\n{_gist(text)}"
                remember(db, ctx.workspace_id, note, "run", execution.id)
        if reviews:
            execution.review_outcome = "rejected" if "rejected" in reviews else "approved"
        execution.status, execution.finished_at = "COMPLETED", utcnow()
        execution.control = None
        log_event(db, execution.id, "execution.completed", "The execution is complete")


def _gist(markdown: str) -> str:
    lines = [x for x in markdown.splitlines() if x and not x.startswith(("#", "*", "|"))]
    return "\n".join(lines)[:800]
