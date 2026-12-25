"""SQLAlchemy 2.0 models. The matching schema is created by Alembic, never by create_all()."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    LargeBinary,
    Numeric,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 1536


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {  # noqa: RUF012
        str: Text,
        dict: JSONB,
        list: JSONB,
        datetime: DateTime(timezone=True),
    }


class Row:
    """Columns every table with a UUID key shares."""

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


def fk(target: str, ondelete: str = "CASCADE") -> ForeignKey:
    return ForeignKey(target, ondelete=ondelete)


# --- Identity -----------------------------------------------------------------------------


class User(Row, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    password_hash: Mapped[str]
    email_verified_at: Mapped[datetime | None]


class RefreshToken(Row, Base):
    """Tokens from one sign-in share a family. Replaying a used token revokes the family."""

    __tablename__ = "refresh_tokens"
    user_id: Mapped[uuid.UUID] = mapped_column(fk("users.id"))
    family_id: Mapped[uuid.UUID]
    token_hash: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class EmailToken(Row, Base):
    """Single-use links for verifying an address or resetting a password."""

    __tablename__ = "email_tokens"
    user_id: Mapped[uuid.UUID] = mapped_column(fk("users.id"))
    purpose: Mapped[str]
    token_hash: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Workspace(Row, Base):
    __tablename__ = "workspaces"
    name: Mapped[str]
    monthly_token_limit: Mapped[int] = mapped_column(BigInteger)


class WorkspaceMember(Row, Base):
    __tablename__ = "workspace_members"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(fk("users.id"))
    role: Mapped[str]


class Invitation(Row, Base):
    __tablename__ = "invitations"
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    email: Mapped[str]
    role: Mapped[str]
    token_hash: Mapped[str] = mapped_column(unique=True)
    expires_at: Mapped[datetime]
    accepted_at: Mapped[datetime | None]


class ApiKey(Row, Base):
    __tablename__ = "api_keys"
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    created_by: Mapped[uuid.UUID] = mapped_column(fk("users.id"))
    name: Mapped[str]
    prefix: Mapped[str]
    key_hash: Mapped[str] = mapped_column(unique=True)
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class AuditLog(Row, Base):
    __tablename__ = "audit_logs"
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(fk("users.id", "SET NULL"))
    action: Mapped[str]
    target: Mapped[str]


# --- Workflows ----------------------------------------------------------------------------


class Agent(Row, Base):
    """Per-workspace configuration of one specialised agent."""

    __tablename__ = "agents"
    __table_args__ = (UniqueConstraint("workspace_id", "type"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    type: Mapped[str]
    name: Mapped[str]
    instructions: Mapped[str]
    model: Mapped[str | None]
    tools: Mapped[list]


class Workflow(Row, Base):
    __tablename__ = "workflows"
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    name: Mapped[str]
    description: Mapped[str]
    current_version: Mapped[int]
    created_by: Mapped[uuid.UUID | None] = mapped_column(fk("users.id", "SET NULL"))


class WorkflowVersion(Row, Base):
    """Immutable. Saving a workflow adds a version; an execution pins one."""

    __tablename__ = "workflow_versions"
    __table_args__ = (UniqueConstraint("workflow_id", "version"),)
    workflow_id: Mapped[uuid.UUID] = mapped_column(fk("workflows.id"))
    version: Mapped[int]
    definition: Mapped[dict]
    created_by: Mapped[uuid.UUID | None] = mapped_column(fk("users.id", "SET NULL"))


# --- Executions ---------------------------------------------------------------------------


class StoredFile(Row, Base):
    """File bytes live in PostgreSQL, so a row and its content commit or roll back together."""

    __tablename__ = "files"
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    name: Mapped[str]
    content_type: Mapped[str]
    size: Mapped[int]
    content: Mapped[bytes] = mapped_column(LargeBinary)


class Execution(Row, Base):
    __tablename__ = "executions"
    __table_args__ = (UniqueConstraint("workspace_id", "idempotency_key"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(fk("workflows.id", "SET NULL"))
    workflow_name: Mapped[str]
    workflow_version: Mapped[int]
    # Snapshots: later edits to the workflow or its agents cannot change a running execution.
    definition: Mapped[dict]
    agents: Mapped[dict]
    status: Mapped[str]
    control: Mapped[str | None]
    idempotency_key: Mapped[str]
    error: Mapped[str | None]
    result: Mapped[str | None]
    review_outcome: Mapped[str | None]
    report_file_id: Mapped[uuid.UUID | None] = mapped_column(fk("files.id", "SET NULL"))
    lease_owner: Mapped[str | None]
    lease_expires_at: Mapped[datetime | None]
    active_seconds: Mapped[float] = mapped_column(default=0.0)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    created_by: Mapped[uuid.UUID | None] = mapped_column(fk("users.id", "SET NULL"))


class ExecutionTask(Row, Base):
    """One run of one node. A reviewer's correction request creates the next revision."""

    __tablename__ = "execution_tasks"
    __table_args__ = (UniqueConstraint("execution_id", "node_id", "revision"),)
    execution_id: Mapped[uuid.UUID] = mapped_column(fk("executions.id"))
    node_id: Mapped[str]
    revision: Mapped[int]
    type: Mapped[str]
    name: Mapped[str]
    status: Mapped[str]
    attempts: Mapped[int] = mapped_column(default=0)
    output: Mapped[dict | None]
    error: Mapped[str | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class ToolCall(Row, Base):
    __tablename__ = "agent_tool_calls"
    execution_id: Mapped[uuid.UUID] = mapped_column(fk("executions.id"))
    node_id: Mapped[str]
    tool: Mapped[str]
    arguments: Mapped[dict]
    result: Mapped[str | None]
    error: Mapped[str | None]
    duration_ms: Mapped[int]


class ExecutionLog(Base):
    """Append-only event log. The increasing id doubles as the SSE event id."""

    __tablename__ = "execution_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    execution_id: Mapped[uuid.UUID] = mapped_column(fk("executions.id"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    level: Mapped[str]
    event: Mapped[str]
    node_id: Mapped[str | None]
    message: Mapped[str]


class Approval(Row, Base):
    __tablename__ = "approvals"
    __table_args__ = (UniqueConstraint("execution_id", "node_id", "revision"),)
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    execution_id: Mapped[uuid.UUID] = mapped_column(fk("executions.id"))
    node_id: Mapped[str]
    revision: Mapped[int]
    title: Mapped[str]
    # Exactly what the reviewer sees is exactly what is later acted on.
    payload: Mapped[dict]
    status: Mapped[str]
    comment: Mapped[str | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(fk("users.id", "SET NULL"))
    decided_at: Mapped[datetime | None]
    expires_at: Mapped[datetime]


class OutboundEmail(Row, Base):
    """The unique key makes an approved email go out at most once per approval."""

    __tablename__ = "outbound_emails"
    __table_args__ = (UniqueConstraint("approval_id"),)
    approval_id: Mapped[uuid.UUID] = mapped_column(fk("approvals.id"))
    status: Mapped[str]


class UsageRecord(Row, Base):
    __tablename__ = "usage_records"
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    execution_id: Mapped[uuid.UUID | None] = mapped_column(fk("executions.id", "SET NULL"))
    node_id: Mapped[str | None]
    agent: Mapped[str]
    model: Mapped[str]
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    # NULL when the model has no configured price; never guessed.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))


# --- Knowledge and memory -----------------------------------------------------------------


class Document(Row, Base):
    __tablename__ = "documents"
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    file_id: Mapped[uuid.UUID] = mapped_column(fk("files.id"))
    name: Mapped[str]
    status: Mapped[str]
    error: Mapped[str | None]
    chunk_count: Mapped[int] = mapped_column(default=0)


class DocumentChunk(Row, Base):
    __tablename__ = "document_chunks"
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    document_id: Mapped[uuid.UUID] = mapped_column(fk("documents.id"))
    position: Mapped[int]
    page: Mapped[int | None]
    content: Mapped[str]
    # Vectors from different models are not comparable, so searches filter on the model.
    embedding_model: Mapped[str]
    embedding: Mapped[list] = mapped_column(Vector(EMBEDDING_DIM))


class Memory(Row, Base):
    """Facts carried between executions: written by people, or saved from finished runs."""

    __tablename__ = "memories"
    workspace_id: Mapped[uuid.UUID] = mapped_column(fk("workspaces.id"))
    execution_id: Mapped[uuid.UUID | None] = mapped_column(fk("executions.id", "SET NULL"))
    kind: Mapped[str]
    content: Mapped[str]
    embedding_model: Mapped[str]
    embedding: Mapped[list] = mapped_column(Vector(EMBEDDING_DIM))
