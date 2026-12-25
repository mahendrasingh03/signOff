import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Header, Query, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy import func, select

from app.api.auth import Body
from app.api.deps import Access, Db, HumanMember, Member, Paging, Viewer, owned, paginate
from app.db import session_scope
from app.engine.definition import WorkflowDefinition
from app.errors import not_found
from app.models import (
    Approval,
    Execution,
    ExecutionLog,
    ExecutionTask,
    StoredFile,
    ToolCall,
    UsageRecord,
    User,
)
from app.services import executions

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["executions"])
STREAM_SECONDS = 300
POLL_SECONDS = 0.7


def summary(e: Execution) -> dict[str, Any]:
    return {
        "id": e.id,
        "workflow_id": e.workflow_id,
        "workflow_name": e.workflow_name,
        "workflow_version": e.workflow_version,
        "status": e.status,
        "control": e.control,
        "error": e.error,
        "review_outcome": e.review_outcome,
        "active_seconds": e.active_seconds,
        "created_at": e.created_at,
        "started_at": e.started_at,
        "finished_at": e.finished_at,
    }


def event_dict(log: ExecutionLog) -> dict[str, Any]:
    return {
        "id": log.id,
        "time": log.created_at,
        "level": log.level,
        "event": log.event,
        "node_id": log.node_id,
        "message": log.message,
    }


def approval_dict(a: Approval, workflow_name: str, decided_by: str | None = None) -> dict[str, Any]:
    return {
        "id": a.id,
        "execution_id": a.execution_id,
        "workflow_name": workflow_name,
        "node_id": a.node_id,
        "title": a.title,
        "payload": a.payload,
        "status": a.status,
        "comment": a.comment,
        "decided_by": decided_by,
        "decided_at": a.decided_at,
        "expires_at": a.expires_at,
        "created_at": a.created_at,
    }


@router.get("/executions")
def list_executions(
    access: Viewer,
    paging: Paging,
    db: Db,
    status: Annotated[list[str] | None, Query()] = None,
    workflow_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    query = select(Execution).where(Execution.workspace_id == access.workspace_id)
    if status:
        query = query.where(Execution.status.in_(status))
    if workflow_id:
        query = query.where(Execution.workflow_id == workflow_id)
    return paginate(db, query.order_by(Execution.created_at.desc()), paging, summary)


@router.get("/executions/{execution_id}")
def get_execution(execution_id: uuid.UUID, access: Viewer, db: Db) -> dict[str, Any]:
    e = owned(db, Execution, execution_id, access)

    def rows(model: Any) -> Any:
        query = select(model).where(model.execution_id == e.id)
        return db.scalars(query.order_by(model.created_at)).all()

    usage = db.execute(
        select(
            UsageRecord.node_id,
            func.sum(UsageRecord.input_tokens),
            func.sum(UsageRecord.output_tokens),
            func.sum(UsageRecord.cost_usd),
            func.count(),
            func.count(UsageRecord.cost_usd),
        )
        .where(UsageRecord.execution_id == e.id)
        .group_by(UsageRecord.node_id)
    ).all()
    logs = db.scalars(
        select(ExecutionLog)
        .where(ExecutionLog.execution_id == e.id)
        .order_by(ExecutionLog.id.desc())
        .limit(500)
    ).all()
    return {
        **summary(e),
        "goal": e.definition["goal"],
        "definition": WorkflowDefinition.model_validate(e.definition).model_dump(),
        "result": e.result,
        "has_pdf": e.report_file_id is not None,
        "tasks": [
            {
                "node_id": t.node_id, "revision": t.revision, "type": t.type, "name": t.name,
                "status": t.status, "attempts": t.attempts, "error": t.error,
                "text": (t.output or {}).get("text"), "outcome": (t.output or {}).get("outcome"),
                "sources": (t.output or {}).get("sources", []),
                "started_at": t.started_at, "finished_at": t.finished_at,
            }
            for t in rows(ExecutionTask)
        ],
        "tool_calls": [
            {
                "id": c.id, "node_id": c.node_id, "tool": c.tool, "arguments": c.arguments,
                "result": c.result, "error": c.error, "duration_ms": c.duration_ms,
            }
            for c in rows(ToolCall)
        ],
        "usage": [
            {
                "node_id": u[0], "input_tokens": u[1], "output_tokens": u[2],
                "cost_usd": u[3], "calls": u[4], "unpriced_calls": u[4] - u[5],
            }
            for u in usage
        ],
        "approvals": [approval_dict(a, e.workflow_name) for a in rows(Approval)],
        "logs": [event_dict(x) for x in reversed(logs)],
    }  # fmt: skip


@router.get("/executions/{execution_id}/report.pdf")
def download_report(execution_id: uuid.UUID, access: Viewer, db: Db) -> Response:
    e = owned(db, Execution, execution_id, access)
    file = owned(db, StoredFile, e.report_file_id, access) if e.report_file_id else None
    if file is None:
        raise not_found("Report")
    return Response(
        file.content,
        media_type=file.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.name, safe='')}"
        },
    )


@router.get("/executions/{execution_id}/stream")
def stream_execution(
    execution_id: uuid.UUID,
    access: Viewer,
    db: Db,
    last_event_id: Annotated[int, Header(ge=0)] = 0,
) -> StreamingResponse:
    """Server-Sent Events. Reconnect with Last-Event-ID to continue without gaps or repeats."""
    execution = owned(db, Execution, execution_id, access)
    return StreamingResponse(
        _events(execution.id, last_event_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _read_events(execution_id: uuid.UUID, after: int) -> tuple[str | None, list[dict[str, Any]]]:
    with session_scope() as db:
        # Status first: if it is final, every event is already committed and will be read below.
        status = db.scalar(select(Execution.status).where(Execution.id == execution_id))
        rows = db.scalars(
            select(ExecutionLog)
            .where(ExecutionLog.execution_id == execution_id, ExecutionLog.id > after)
            .order_by(ExecutionLog.id)
            .limit(200)
        ).all()
        return status, [event_dict(r) for r in rows]


async def _events(execution_id: uuid.UUID, after: int) -> AsyncIterator[str]:
    """Reads the event table, so it works whichever worker or API process is involved."""
    started = last_sent = time.monotonic()
    # Streams end after a while, so the client reconnects and is authorised again.
    while time.monotonic() - started < STREAM_SECONDS:
        status, events = await run_in_threadpool(_read_events, execution_id, after)
        for event in events:
            after = event["id"]
            yield f"id: {after}\nevent: log\ndata: {json.dumps(event, default=str)}\n\n"
            last_sent = time.monotonic()
        if not events:
            if status is None or status in executions.FINISHED:
                yield f"event: end\ndata: {json.dumps({'status': status})}\n\n"
                return
            if time.monotonic() - last_sent > 15:
                yield ": keep-alive\n\n"
                last_sent = time.monotonic()
            await asyncio.sleep(POLL_SECONDS)


def _control(action: Any, execution_id: uuid.UUID, access: Access, db: Any) -> dict[str, Any]:
    execution = owned(db, Execution, execution_id, access)
    action(db, execution)
    return summary(execution)


@router.post("/executions/{execution_id}/pause")
def pause_execution(execution_id: uuid.UUID, access: Member, db: Db) -> dict[str, Any]:
    return _control(executions.pause, execution_id, access, db)


@router.post("/executions/{execution_id}/resume")
def resume_execution(execution_id: uuid.UUID, access: Member, db: Db) -> dict[str, Any]:
    return _control(executions.resume, execution_id, access, db)


@router.post("/executions/{execution_id}/cancel")
def cancel_execution(execution_id: uuid.UUID, access: Member, db: Db) -> dict[str, Any]:
    return _control(executions.cancel, execution_id, access, db)


@router.post("/executions/{execution_id}/retry")
def retry_execution(execution_id: uuid.UUID, access: Member, db: Db) -> dict[str, Any]:
    return _control(executions.retry, execution_id, access, db)


# --- Approvals ----------------------------------------------------------------------------


class DecisionBody(Body):
    comment: str | None = Field(default=None, max_length=1000)


@router.get("/approvals", tags=["approvals"])
def list_approvals(access: Viewer, paging: Paging, db: Db, pending: bool = False) -> dict[str, Any]:
    where = [Approval.workspace_id == access.workspace_id]
    if pending:
        where.append(Approval.status == "PENDING")
    rows = db.execute(
        select(Approval, Execution.workflow_name, User.name)
        .join(Execution, Execution.id == Approval.execution_id)
        .join(User, User.id == Approval.decided_by, isouter=True)
        .where(*where)
        .order_by(Approval.created_at.desc())
        .limit(paging.limit)
        .offset(paging.offset)
    ).all()
    total = db.scalar(select(func.count()).select_from(Approval).where(*where))
    return {
        "items": [approval_dict(*r) for r in rows],
        "total": total,
        "limit": paging.limit,
        "offset": paging.offset,
    }


# HumanMember: an API key must never be able to approve what an agent wants to do.
@router.post("/approvals/{approval_id}/approve", status_code=204, tags=["approvals"])
def approve(approval_id: uuid.UUID, body: DecisionBody, access: HumanMember, db: Db) -> None:
    executions.decide(
        db, owned(db, Approval, approval_id, access), access.user.id, True, body.comment
    )


@router.post("/approvals/{approval_id}/reject", status_code=204, tags=["approvals"])
def reject(approval_id: uuid.UUID, body: DecisionBody, access: HumanMember, db: Db) -> None:
    executions.decide(
        db, owned(db, Approval, approval_id, access), access.user.id, False, body.comment
    )
