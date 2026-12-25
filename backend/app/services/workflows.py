import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.engine.definition import WorkflowDefinition
from app.engine.llm import LLMError, get_llm
from app.engine.planner import make_plan
from app.errors import AppError
from app.models import Document, Workflow, WorkflowVersion
from app.services.events import audit
from app.services.knowledge import recall
from app.services.usage import check_workspace_budget, record_usage


def create(
    db: Session,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    name: str,
    description: str,
    definition: WorkflowDefinition,
) -> Workflow:
    workflow = Workflow(
        workspace_id=workspace_id, name=name, description=description, current_version=1,
        created_by=user_id,
    )  # fmt: skip
    db.add(workflow)
    db.flush()
    _add_version(db, workflow, user_id, definition)
    audit(db, workspace_id, user_id, "workflow.created", name)
    return workflow


def save_version(
    db: Session, workflow: Workflow, user_id: uuid.UUID, definition: WorkflowDefinition
) -> None:
    if definition.model_dump() == load_definition(db, workflow).model_dump():
        return
    workflow.current_version += 1
    _add_version(db, workflow, user_id, definition)
    audit(db, workflow.workspace_id, user_id, "workflow.updated", workflow.name)


def _add_version(
    db: Session, workflow: Workflow, user_id: uuid.UUID, definition: WorkflowDefinition
) -> None:
    db.add(
        WorkflowVersion(
            workflow_id=workflow.id, version=workflow.current_version,
            definition=definition.model_dump(), created_by=user_id,
        )
    )  # fmt: skip


def load_definition(
    db: Session, workflow: Workflow, version: int | None = None
) -> WorkflowDefinition:
    stored = db.scalar(
        select(WorkflowVersion.definition).where(
            WorkflowVersion.workflow_id == workflow.id,
            WorkflowVersion.version == (version or workflow.current_version),
        )
    )
    if stored is None:
        raise AppError(404, "not_found", "That version does not exist")
    return WorkflowDefinition.model_validate(stored)


def generate(db: Session, workspace_id: uuid.UUID, goal: str) -> dict[str, Any]:
    """Plan a workflow without saving it, so a person can read it before anything runs."""
    if problem := check_workspace_budget(db, workspace_id):
        raise AppError(402, "budget_exceeded", problem)
    documents = db.scalars(
        select(Document.name).where(
            Document.workspace_id == workspace_id, Document.status == "READY"
        )
    ).all()
    memories = recall(db, workspace_id, goal)
    try:
        name, definition = make_plan(
            get_llm(), goal, list(documents), memories,
            lambda reply: record_usage(db, workspace_id, reply, "orchestrator"),
        )  # fmt: skip
    except LLMError as error:
        db.commit()  # keep the usage of the failed attempts
        raise AppError(502, "planning_failed", f"Planning failed. {error}") from error
    db.commit()
    return {"name": name, "definition": definition.model_dump()}
