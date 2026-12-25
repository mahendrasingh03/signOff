import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.engine.llm import LLMReply, price
from app.models import UsageRecord, Workspace, utcnow

_TOKENS = func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0)


def record_usage(
    db: Session,
    workspace_id: uuid.UUID,
    reply: LLMReply,
    agent: str,
    execution_id: uuid.UUID | None = None,
    node_id: str | None = None,
) -> None:
    db.add(
        UsageRecord(
            workspace_id=workspace_id,
            execution_id=execution_id,
            node_id=node_id,
            agent=agent,
            model=reply.model,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
            cost_usd=price(reply.model, reply.input_tokens, reply.output_tokens),
        )
    )


def tokens_used(db: Session, execution_id: uuid.UUID) -> int:
    return int(db.scalar(select(_TOKENS).where(UsageRecord.execution_id == execution_id)))


def tokens_this_month(db: Session, workspace_id: uuid.UUID) -> int:
    month = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    query = select(_TOKENS).where(
        UsageRecord.workspace_id == workspace_id, UsageRecord.created_at >= month
    )
    return int(db.scalar(query))


def check_workspace_budget(db: Session, workspace_id: uuid.UUID) -> str | None:
    """Return why no more model calls are allowed, or None."""
    limit = db.scalar(select(Workspace.monthly_token_limit).where(Workspace.id == workspace_id))
    if tokens_this_month(db, workspace_id) >= limit:
        return f"The workspace reached its monthly limit of {limit:,} tokens"
    return None
