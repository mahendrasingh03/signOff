"""Signoff as an MCP server, so MCP clients such as Claude Desktop can use a workspace.

Run with: SIGNOFF_API_KEY=so_... python -m app.mcp_server

It has the same rights as the API key. It can start workflows but cannot approve anything:
approvals always need a signed-in person.
"""

import os
import uuid
from typing import Any

from mcp.server import MCPServer
from sqlalchemy import select

from app.db import session_scope
from app.models import ApiKey, Execution, Workflow, WorkspaceMember
from app.security import hash_token
from app.services import executions, knowledge

server = MCPServer(
    "signoff",
    instructions="Start Signoff workflows, read their results and search workspace documents.",
)


def _identity(db: Any) -> tuple[uuid.UUID, uuid.UUID]:
    """Return (workspace id, user id). Checked on each call, so revoking a key works at once."""
    row = db.execute(
        select(ApiKey.workspace_id, ApiKey.created_by, WorkspaceMember.role)
        .join(
            WorkspaceMember,
            (WorkspaceMember.workspace_id == ApiKey.workspace_id)
            & (WorkspaceMember.user_id == ApiKey.created_by),
        )
        .where(
            ApiKey.key_hash == hash_token(os.environ.get("SIGNOFF_API_KEY", "")),
            ApiKey.revoked_at.is_(None),
        )
    ).first()
    if row is None or row[2] == "VIEWER":
        raise PermissionError("SIGNOFF_API_KEY is missing, revoked or not allowed to do this")
    return row[0], row[1]


def _find(db: Any, model: Any, row_id: str, workspace_id: uuid.UUID) -> Any:
    found = db.scalar(
        select(model).where(model.id == uuid.UUID(row_id), model.workspace_id == workspace_id)
    )
    if found is None:
        raise ValueError(f"{model.__name__} not found")
    return found


@server.tool()
def list_workflows() -> list[dict[str, str]]:
    """List the workflows in this workspace."""
    with session_scope() as db:
        workspace_id, _ = _identity(db)
        rows = db.scalars(select(Workflow).where(Workflow.workspace_id == workspace_id)).all()
        return [{"id": str(w.id), "name": w.name, "description": w.description} for w in rows]


@server.tool()
def run_workflow(workflow_id: str) -> dict[str, str]:
    """Start a workflow. Returns an execution id to pass to get_execution."""
    with session_scope() as db:
        workspace_id, user_id = _identity(db)
        workflow = _find(db, Workflow, workflow_id, workspace_id)
        execution, _ = executions.start(db, workflow, user_id, str(uuid.uuid4()))
        return {"execution_id": str(execution.id), "status": execution.status}


@server.tool()
def get_execution(execution_id: str) -> dict[str, str | None]:
    """Get an execution's status and, once it has finished, its report in Markdown."""
    with session_scope() as db:
        workspace_id, _ = _identity(db)
        e = _find(db, Execution, execution_id, workspace_id)
        return {"status": e.status, "error": e.error, "result": e.result}


@server.tool()
def search_documents(query: str) -> list[dict[str, Any]]:
    """Search the documents uploaded to this workspace."""
    with session_scope() as db:
        workspace_id, _ = _identity(db)
        return [
            {"document": p.document_name, "page": p.page, "text": p.content}
            for p in knowledge.search_documents(db, workspace_id, query)
        ]


if __name__ == "__main__":
    server.run()
