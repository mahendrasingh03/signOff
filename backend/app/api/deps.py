"""Who is calling, what they may touch, and how often."""

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

import redis
from fastapi import Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.errors import AppError, forbidden, not_found, unauthorized
from app.models import ApiKey, User, WorkspaceMember, utcnow
from app.security import hash_token, read_access_token

logger = logging.getLogger("signoff.api")
API_KEY_PREFIX = "so_"
RANK = {"VIEWER": 0, "MEMBER": 1, "ADMIN": 2, "OWNER": 3}

Db = Annotated[Session, Depends(get_db)]

redis_client = redis.Redis.from_url(
    get_settings().redis_url, socket_timeout=1, socket_connect_timeout=1
)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def enforce_rate(bucket: str, limit: int, window: int = 60) -> None:
    """Fixed-window limit. If Redis is down, requests pass: availability beats throttling here."""
    key = f"rate:{bucket}:{int(time.time()) // window}"
    try:
        count = int(redis_client.incr(key))
        if count == 1:
            redis_client.expire(key, window * 2)
    except redis.RedisError:
        logger.warning("Rate limiting is off: Redis is unreachable")
        return
    if count > limit:
        raise AppError(429, "rate_limited", "Too many requests. Wait a minute and try again.")


@dataclass
class Identity:
    user: User
    api_key: ApiKey | None = None


def identify(request: Request, db: Db) -> Identity:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise unauthorized()
    if token.startswith(API_KEY_PREFIX):
        key = db.scalar(
            select(ApiKey).where(ApiKey.key_hash == hash_token(token), ApiKey.revoked_at.is_(None))
        )
        user = db.get(User, key.created_by) if key else None
        if key is None or user is None:
            raise unauthorized("That API key is not valid")
        enforce_rate(f"key:{key.id}", get_settings().api_rate_limit_per_minute)
        key.last_used_at = utcnow()
        db.commit()
        return Identity(user, key)
    user = db.get(User, read_access_token(token))
    if user is None:
        raise unauthorized()
    enforce_rate(f"user:{user.id}", get_settings().api_rate_limit_per_minute)
    return Identity(user)


def signed_in(identity: Annotated[Identity, Depends(identify)]) -> User:
    """For account-level routes, which API keys cannot use."""
    if identity.api_key:
        raise forbidden("API keys cannot use this endpoint")
    return identity.user


CurrentUser = Annotated[User, Depends(signed_in)]


@dataclass
class Access:
    """Proof that the caller belongs to the workspace in the path."""

    user: User
    workspace_id: uuid.UUID
    role: str


def require(role: str, api_keys: bool = True) -> Callable[..., Access]:
    """Every workspace route depends on this, so no route can forget the membership check."""

    def check(
        workspace_id: uuid.UUID, identity: Annotated[Identity, Depends(identify)], db: Db
    ) -> Access:
        key = identity.api_key
        member_role = db.scalar(
            select(WorkspaceMember.role).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == identity.user.id,
            )
        )
        if member_role is None or (key and key.workspace_id != workspace_id):
            raise not_found("Workspace")  # do not confirm that it exists
        if key:
            if not api_keys:
                raise forbidden("API keys cannot do this")
            member_role = min(member_role, "MEMBER", key=lambda r: RANK[r])
        if RANK[member_role] < RANK[role]:
            raise forbidden()
        return Access(identity.user, workspace_id, member_role)

    return check


Viewer = Annotated[Access, Depends(require("VIEWER"))]
Member = Annotated[Access, Depends(require("MEMBER"))]
HumanMember = Annotated[Access, Depends(require("MEMBER", api_keys=False))]
Admin = Annotated[Access, Depends(require("ADMIN", api_keys=False))]
Owner = Annotated[Access, Depends(require("OWNER", api_keys=False))]


def owned[M](db: Session, model: type[M], row_id: uuid.UUID, access: Access) -> M:
    """Load a row by id and workspace together. Another workspace's row looks missing."""
    row = db.scalar(
        select(model).where(model.id == row_id, model.workspace_id == access.workspace_id)  # type: ignore[attr-defined]
    )
    if row is None:
        raise not_found(model.__name__)
    return row


class PageParams(BaseModel):
    limit: int
    offset: int


def page_params(
    limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0)] = 0
) -> PageParams:
    return PageParams(limit=limit, offset=offset)


Paging = Annotated[PageParams, Depends(page_params)]


def paginate(db: Session, query: Any, paging: PageParams, to_dict: Callable[[Any], Any]) -> Any:
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    rows = db.scalars(query.limit(paging.limit).offset(paging.offset)).all()
    return {
        "items": [to_dict(r) for r in rows],
        "total": total,
        "limit": paging.limit,
        "offset": paging.offset,
    }
