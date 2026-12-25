import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, Response
from pydantic import Field
from sqlalchemy import select

from app.api.auth import Body
from app.api.deps import Db, Member, Paging, Viewer, enforce_rate, owned, paginate
from app.api.executions import summary
from app.engine.definition import WorkflowDefinition, find_problems
from app.models import Workflow, WorkflowVersion
from app.services import executions, workflows
from app.services.events import audit

router = APIRouter(prefix="/workspaces/{workspace_id}/workflows", tags=["workflows"])


class WorkflowBody(Body):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    definition: WorkflowDefinition


class WorkflowPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    definition: WorkflowDefinition | None = None


class GoalBody(Body):
    goal: str = Field(min_length=3, max_length=4000)


def row(workflow: Workflow) -> dict[str, Any]:
    return {
        "id": workflow.id,
        "name": workflow.name,
        "description": workflow.description,
        "version": workflow.current_version,
        "created_at": workflow.created_at,
        "updated_at": workflow.updated_at,
    }


def detail(db: Any, workflow: Workflow, version: int | None = None) -> dict[str, Any]:
    definition = workflows.load_definition(db, workflow, version)
    return {
        **row(workflow),
        "definition": definition.model_dump(),
        "problems": [p.model_dump() for p in find_problems(definition)],
    }


@router.post("", status_code=201)
def create_workflow(body: WorkflowBody, access: Member, db: Db) -> dict[str, Any]:
    """Drafts may be incomplete: problems are reported here and block only execution."""
    workflow = workflows.create(
        db, access.workspace_id, access.user.id, body.name, body.description, body.definition
    )
    db.commit()
    return detail(db, workflow)


@router.get("")
def list_workflows(access: Viewer, paging: Paging, db: Db) -> dict[str, Any]:
    query = (
        select(Workflow)
        .where(Workflow.workspace_id == access.workspace_id)
        .order_by(Workflow.updated_at.desc())
    )
    return paginate(db, query, paging, row)


@router.post("/generate")
def generate_workflow(body: GoalBody, access: Member, db: Db) -> dict[str, Any]:
    enforce_rate(f"generate:{access.workspace_id}", 20)
    return workflows.generate(db, access.workspace_id, body.goal)


@router.post("/validate")
def validate_workflow(body: WorkflowDefinition, access: Viewer) -> dict[str, Any]:
    return {"problems": [p.model_dump() for p in find_problems(body)]}


@router.get("/{workflow_id}")
def get_workflow(
    workflow_id: uuid.UUID, access: Viewer, db: Db, version: int | None = None
) -> dict[str, Any]:
    return detail(db, owned(db, Workflow, workflow_id, access), version)


@router.get("/{workflow_id}/versions")
def list_versions(workflow_id: uuid.UUID, access: Viewer, db: Db) -> list[dict[str, Any]]:
    workflow = owned(db, Workflow, workflow_id, access)
    rows = db.execute(
        select(WorkflowVersion.version, WorkflowVersion.created_at)
        .where(WorkflowVersion.workflow_id == workflow.id)
        .order_by(WorkflowVersion.version.desc())
    ).all()
    return [{"version": r[0], "created_at": r[1]} for r in rows]


@router.patch("/{workflow_id}")
def update_workflow(
    workflow_id: uuid.UUID, body: WorkflowPatch, access: Member, db: Db
) -> dict[str, Any]:
    workflow = owned(db, Workflow, workflow_id, access)
    db.refresh(workflow, with_for_update=True)
    if body.name is not None:
        workflow.name = body.name
    if body.description is not None:
        workflow.description = body.description
    if body.definition is not None:
        workflows.save_version(db, workflow, access.user.id, body.definition)
    db.commit()
    return detail(db, workflow)


@router.post("/{workflow_id}/duplicate", status_code=201)
def duplicate_workflow(workflow_id: uuid.UUID, access: Member, db: Db) -> dict[str, Any]:
    original = owned(db, Workflow, workflow_id, access)
    copy = workflows.create(
        db, access.workspace_id, access.user.id, f"{original.name[:110]} (copy)",
        original.description, workflows.load_definition(db, original),
    )  # fmt: skip
    db.commit()
    return detail(db, copy)


@router.delete("/{workflow_id}", status_code=204)
def delete_workflow(workflow_id: uuid.UUID, access: Member, db: Db) -> None:
    """Past executions stay: each holds its own snapshot of the definition."""
    workflow = owned(db, Workflow, workflow_id, access)
    audit(db, access.workspace_id, access.user.id, "workflow.deleted", workflow.name)
    db.delete(workflow)
    db.commit()


@router.post("/{workflow_id}/execute", status_code=202)
def execute_workflow(
    workflow_id: uuid.UUID,
    access: Member,
    db: Db,
    response: Response,
    idempotency_key: Annotated[str | None, Header(min_length=8, max_length=100)] = None,
) -> dict[str, Any]:
    enforce_rate(f"execute:{access.workspace_id}", 30)
    execution, created = executions.start(
        db, owned(db, Workflow, workflow_id, access), access.user.id,
        idempotency_key or str(uuid.uuid4()),
    )  # fmt: skip
    if not created:
        response.status_code = 200
    return summary(execution)
