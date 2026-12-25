"""Writes to the execution event log, which feeds both the UI timeline and SSE."""

import logging
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import AuditLog, ExecutionLog

logger = logging.getLogger("signoff.execution")


def log_event(
    db: Session,
    execution_id: uuid.UUID,
    event: str,
    message: str,
    node_id: str | None = None,
    level: str = "info",
) -> None:
    # Parallel agents write at once. Without this lock, a higher id could commit before a lower
    # one, and an SSE reader that had moved past the higher id would never see the lower one.
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"execution-log:{execution_id}"},
    )
    db.add(
        ExecutionLog(
            execution_id=execution_id,
            level=level,
            event=event,
            node_id=node_id,
            message=message[:2000],
        )
    )
    db.flush()
    logger.log(
        logging.getLevelNamesMapping()[level.upper()],
        message,
        extra={"fields": {"event": event, "node_id": node_id, "execution_id": str(execution_id)}},
    )


def audit(
    db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID | None, action: str, target: str
) -> None:
    db.add(AuditLog(workspace_id=workspace_id, user_id=user_id, action=action, target=target))
