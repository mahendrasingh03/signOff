import uuid
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import Field, field_validator
from sqlalchemy import func, select

from app.api.auth import Body, EmailBody, TokenBody
from app.api.deps import RANK, Access, Admin, CurrentUser, Db, Paging, Viewer, owned
from app.config import get_settings
from app.engine.agents import DEFAULT_AGENTS
from app.engine.definition import TOOLS_BY_TYPE
from app.errors import AppError, conflict, forbidden, invalid, not_found
from app.models import (
    Agent,
    ApiKey,
    AuditLog,
    Invitation,
    User,
    Workspace,
    WorkspaceMember,
    utcnow,
)
from app.security import hash_token, new_token
from app.services import queue
from app.services.events import audit
from app.services.usage import tokens_this_month

router = APIRouter(tags=["workspaces"])
Role = Literal["ADMIN", "MEMBER", "VIEWER"]


class WorkspaceBody(Body):
    name: str = Field(min_length=1, max_length=80)


class WorkspacePatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    monthly_token_limit: int | None = Field(default=None, ge=0, le=10**10)


class InviteBody(EmailBody):
    role: Role = "MEMBER"


class RoleBody(Body):
    role: Role


class KeyBody(Body):
    name: str = Field(min_length=1, max_length=80)


class AgentPatch(Body):
    instructions: str | None = Field(default=None, max_length=4000)
    model: str | None = Field(default=None, max_length=100)
    tools: list[str] | None = None

    @field_validator("model")
    @classmethod
    def _blank(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceBody, user: CurrentUser, db: Db) -> dict[str, Any]:
    workspace = Workspace(
        name=body.name, monthly_token_limit=get_settings().default_monthly_token_limit
    )
    db.add(workspace)
    db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="OWNER"))
    for kind, defaults in DEFAULT_AGENTS.items():
        db.add(
            Agent(workspace_id=workspace.id, type=kind, tools=list(TOOLS_BY_TYPE[kind]), **defaults)
        )
    audit(db, workspace.id, user.id, "workspace.created", workspace.name)
    db.commit()
    return {"id": workspace.id, "name": workspace.name, "role": "OWNER"}


@router.get("/workspaces")
def list_workspaces(user: CurrentUser, db: Db) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Workspace.id, Workspace.name, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id)
        .order_by(Workspace.created_at)
    ).all()
    return [{"id": r[0], "name": r[1], "role": r[2]} for r in rows]


@router.get("/workspaces/{workspace_id}")
def get_workspace(access: Viewer, db: Db) -> dict[str, Any]:
    workspace = db.get(Workspace, access.workspace_id)
    assert workspace is not None
    settings = get_settings()
    return {
        "id": workspace.id,
        "name": workspace.name,
        "role": access.role,
        "monthly_token_limit": workspace.monthly_token_limit,
        "tokens_this_month": tokens_this_month(db, workspace.id),
        "demo_mode": settings.llm_provider == "demo",
        "default_model": "demo" if settings.llm_provider == "demo" else settings.llm_model,
    }


@router.patch("/workspaces/{workspace_id}")
def update_workspace(body: WorkspacePatch, access: Admin, db: Db) -> dict[str, Any]:
    workspace = db.get(Workspace, access.workspace_id)
    assert workspace is not None
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(workspace, field, value)
    audit(db, workspace.id, access.user.id, "workspace.updated", workspace.name)
    db.commit()
    return get_workspace(access, db)


# --- Members ------------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/members")
def list_members(access: Viewer, db: Db) -> dict[str, Any]:
    members = db.execute(
        select(User.id, User.name, User.email, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == access.workspace_id)
        .order_by(WorkspaceMember.created_at)
    ).all()
    invitations = db.scalars(
        select(Invitation)
        .where(
            Invitation.workspace_id == access.workspace_id,
            Invitation.accepted_at.is_(None),
            Invitation.expires_at > utcnow(),
        )
        .order_by(Invitation.created_at)
    ).all()
    return {
        "members": [{"user_id": m[0], "name": m[1], "email": m[2], "role": m[3]} for m in members],
        "invitations": [{"id": i.id, "email": i.email, "role": i.role} for i in invitations],
    }


@router.post("/workspaces/{workspace_id}/members", status_code=201)
def invite_member(body: InviteBody, access: Admin, db: Db) -> dict[str, Any]:
    already = db.scalar(
        select(WorkspaceMember.id)
        .join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == access.workspace_id, User.email == body.email)
    )
    if already:
        raise conflict("That person is already a member")
    token, token_hash = new_token()
    invitation = Invitation(
        workspace_id=access.workspace_id, email=body.email, role=body.role,
        token_hash=token_hash, expires_at=utcnow() + timedelta(days=7),
    )  # fmt: skip
    db.add(invitation)
    audit(db, access.workspace_id, access.user.id, "member.invited", f"{body.email} ({body.role})")
    db.commit()
    link = f"{get_settings().app_url}/invite#token={token}"
    queue.send_email(body.email, "You are invited to Signoff", f"Join the workspace:\n\n{link}")
    return {"id": invitation.id, "email": invitation.email, "role": invitation.role}


@router.post("/invitations/accept")
def accept_invitation(body: TokenBody, user: CurrentUser, db: Db) -> dict[str, Any]:
    invitation = db.scalar(
        select(Invitation).where(Invitation.token_hash == hash_token(body.token)).with_for_update()
    )
    if invitation is None or invitation.accepted_at or invitation.expires_at < utcnow():
        raise AppError(400, "invalid_token", "This invitation is invalid or has expired")
    if invitation.email != user.email:
        raise forbidden(f"This invitation is for {invitation.email}")
    invitation.accepted_at = utcnow()
    user.email_verified_at = user.email_verified_at or utcnow()  # the link came by email
    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == invitation.workspace_id,
            WorkspaceMember.user_id == user.id,
        )
    )
    if member is None:
        db.add(
            WorkspaceMember(
                workspace_id=invitation.workspace_id, user_id=user.id, role=invitation.role
            )
        )
        audit(db, invitation.workspace_id, user.id, "member.joined", user.email)
    db.commit()
    return {"workspace_id": invitation.workspace_id}


@router.delete("/workspaces/{workspace_id}/invitations/{invitation_id}", status_code=204)
def revoke_invitation(invitation_id: uuid.UUID, access: Admin, db: Db) -> None:
    invitation = owned(db, Invitation, invitation_id, access)
    audit(db, access.workspace_id, access.user.id, "invitation.revoked", invitation.email)
    db.delete(invitation)
    db.commit()


def _member(db: Any, access: Access, user_id: uuid.UUID) -> WorkspaceMember:
    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == access.workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    if member is None:
        raise not_found("Member")
    if member.role == "OWNER":
        raise forbidden("The owner cannot be changed or removed")
    if RANK[member.role] >= RANK[access.role]:
        raise forbidden("You can only manage people with a lower role than yours")
    return member


@router.patch("/workspaces/{workspace_id}/members/{user_id}", status_code=204)
def change_role(user_id: uuid.UUID, body: RoleBody, access: Admin, db: Db) -> None:
    member = _member(db, access, user_id)
    member.role = body.role
    audit(db, access.workspace_id, access.user.id, "member.role_changed", f"{user_id} {body.role}")
    db.commit()


@router.delete("/workspaces/{workspace_id}/members/{user_id}", status_code=204)
def remove_member(user_id: uuid.UUID, access: Admin, db: Db) -> None:
    member = _member(db, access, user_id)
    # Their API keys stop working too, because keys act with their creator's membership.
    db.delete(member)
    audit(db, access.workspace_id, access.user.id, "member.removed", str(user_id))
    db.commit()


# --- API keys and audit log ---------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/api-keys")
def list_api_keys(access: Admin, db: Db) -> list[dict[str, Any]]:
    keys = db.scalars(
        select(ApiKey)
        .where(ApiKey.workspace_id == access.workspace_id, ApiKey.revoked_at.is_(None))
        .order_by(ApiKey.created_at)
    ).all()
    return [
        {"id": k.id, "name": k.name, "prefix": k.prefix, "last_used_at": k.last_used_at,
         "created_at": k.created_at}
        for k in keys
    ]  # fmt: skip


@router.post("/workspaces/{workspace_id}/api-keys", status_code=201)
def create_api_key(body: KeyBody, access: Admin, db: Db) -> dict[str, Any]:
    secret, key_hash = new_token("so_")
    key = ApiKey(
        workspace_id=access.workspace_id, created_by=access.user.id, name=body.name,
        prefix=secret[:9], key_hash=key_hash,
    )  # fmt: skip
    db.add(key)
    audit(db, access.workspace_id, access.user.id, "api_key.created", body.name)
    db.commit()
    return {"id": key.id, "name": key.name, "key": secret}  # shown once, never stored


@router.delete("/workspaces/{workspace_id}/api-keys/{key_id}", status_code=204)
def revoke_api_key(key_id: uuid.UUID, access: Admin, db: Db) -> None:
    key = owned(db, ApiKey, key_id, access)
    key.revoked_at = utcnow()
    audit(db, access.workspace_id, access.user.id, "api_key.revoked", key.name)
    db.commit()


@router.get("/workspaces/{workspace_id}/audit-logs")
def list_audit_logs(access: Admin, paging: Paging, db: Db) -> dict[str, Any]:
    rows = db.execute(
        select(AuditLog, User.name)
        .join(User, User.id == AuditLog.user_id, isouter=True)
        .where(AuditLog.workspace_id == access.workspace_id)
        .order_by(AuditLog.created_at.desc())
        .limit(paging.limit)
        .offset(paging.offset)
    ).all()
    total = db.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.workspace_id == access.workspace_id)
    )
    items = [
        {"id": a.id, "action": a.action, "target": a.target, "user": name,
         "created_at": a.created_at}
        for a, name in rows
    ]  # fmt: skip
    return {"items": items, "total": total, "limit": paging.limit, "offset": paging.offset}


# --- Agents -------------------------------------------------------------------------------


def agent_dict(agent: Agent) -> dict[str, Any]:
    return {
        "id": agent.id,
        "type": agent.type,
        "name": agent.name,
        "instructions": agent.instructions,
        "model": agent.model,
        "tools": agent.tools,
        "available_tools": TOOLS_BY_TYPE[agent.type],
    }


@router.get("/workspaces/{workspace_id}/agents")
def list_agents(access: Viewer, db: Db) -> list[dict[str, Any]]:
    agents = db.scalars(select(Agent).where(Agent.workspace_id == access.workspace_id)).all()
    order = list(DEFAULT_AGENTS)
    return [agent_dict(a) for a in sorted(agents, key=lambda a: order.index(a.type))]


@router.patch("/workspaces/{workspace_id}/agents/{agent_id}")
def update_agent(agent_id: uuid.UUID, body: AgentPatch, access: Admin, db: Db) -> dict[str, Any]:
    agent = owned(db, Agent, agent_id, access)
    changes = body.model_dump(exclude_unset=True)
    if (tools := changes.get("tools")) is not None:
        if extra := [t for t in tools if t not in TOOLS_BY_TYPE[agent.type]]:
            raise invalid(f"This agent cannot use: {', '.join(extra)}")
    for field, value in changes.items():
        if value is not None or field == "model":
            setattr(agent, field, value)
    audit(db, access.workspace_id, access.user.id, "agent.updated", agent.name)
    db.commit()
    return agent_dict(agent)
