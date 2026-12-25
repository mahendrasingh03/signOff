import uuid
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, Db, client_ip, enforce_rate
from app.config import get_settings
from app.engine.definition import EMAIL_PATTERN
from app.errors import AppError, conflict, unauthorized
from app.models import EmailToken, RefreshToken, User, utcnow
from app.security import (
    DUMMY_HASH,
    create_access_token,
    hash_password,
    hash_token,
    new_token,
    verify_password,
)
from app.services import queue

router = APIRouter(prefix="/auth", tags=["auth"])
COOKIE = "signoff_refresh"
COOKIE_PATH = "/api/v1/auth"
# Two tabs, or a reload that loses the reply, can present the same token twice within moments.
REUSE_GRACE = timedelta(seconds=10)


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmailBody(Body):
    email: str = Field(max_length=254, pattern=EMAIL_PATTERN)

    @field_validator("email")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.lower()


class LoginBody(EmailBody):
    password: str = Field(max_length=200)


class RegisterBody(EmailBody):
    name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=10, max_length=200)


class TokenBody(Body):
    token: str = Field(max_length=200)


class ResetBody(TokenBody):
    password: str = Field(min_length=10, max_length=200)


def _email_link(db: Session, user: User, purpose: str, hours: int, path: str) -> str:
    token, token_hash = new_token()
    db.add(
        EmailToken(
            user_id=user.id, purpose=purpose, token_hash=token_hash,
            expires_at=utcnow() + timedelta(hours=hours),
        )
    )  # fmt: skip
    # After '#', so the token never reaches server logs or Referer headers.
    return f"{get_settings().app_url}/{path}#token={token}"


def _use_email_token(db: Session, token: str, purpose: str) -> User:
    """Single use, even if two requests race: only one UPDATE can match."""
    user_id = db.scalar(
        update(EmailToken)
        .where(
            EmailToken.token_hash == hash_token(token),
            EmailToken.purpose == purpose,
            EmailToken.used_at.is_(None),
            EmailToken.expires_at > utcnow(),
        )
        .values(used_at=utcnow())
        .returning(EmailToken.user_id)
    )
    user = db.get(User, user_id) if user_id else None
    if user is None:
        raise AppError(400, "invalid_token", "This link is invalid or has expired")
    return user


def _session(db: Session, response: Response, user: User, family: uuid.UUID) -> dict[str, Any]:
    settings = get_settings()
    token, token_hash = new_token()
    lifetime = timedelta(days=settings.refresh_token_days)
    db.add(
        RefreshToken(
            user_id=user.id, family_id=family, token_hash=token_hash,
            expires_at=utcnow() + lifetime,
        )
    )  # fmt: skip
    db.commit()
    # HttpOnly keeps it from scripts; Strict plus the narrow path prevents cross-site use.
    response.set_cookie(
        COOKIE, token, max_age=int(lifetime.total_seconds()), path=COOKIE_PATH, httponly=True,
        samesite="strict", secure=settings.app_url.startswith("https://"),
    )  # fmt: skip
    return {
        "access_token": create_access_token(user.id),
        "expires_in": settings.access_token_minutes * 60,
        "user": user_dict(user),
    }


def user_dict(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "email_verified": user.email_verified_at is not None,
    }


@router.post("/register", status_code=201)
def register(body: RegisterBody, request: Request, db: Db) -> dict[str, Any]:
    enforce_rate(f"register:{client_ip(request)}", 10, 3600)
    user = User(email=body.email, name=body.name, password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise conflict("An account with this email already exists") from error
    link = _email_link(db, user, "verify", 48, "verify-email")
    db.commit()
    queue.send_email(user.email, "Confirm your email", f"Confirm your Signoff account:\n\n{link}")
    return {"user": user_dict(user)}


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response, db: Db) -> dict[str, Any]:
    enforce_rate(f"login-ip:{client_ip(request)}", 30)
    enforce_rate(f"login:{body.email}", 10, 300)
    user = db.scalar(select(User).where(User.email == body.email))
    valid = verify_password(body.password, user.password_hash if user else DUMMY_HASH)
    if user is None or not valid:
        raise unauthorized("The email or password is wrong")
    if get_settings().require_email_verification and user.email_verified_at is None:
        raise AppError(403, "email_not_verified", "Confirm your email first, then sign in")
    return _session(db, response, user, uuid.uuid4())


@router.post("/refresh")
def refresh(
    request: Request,
    response: Response,
    db: Db,
    signoff_refresh: Annotated[str | None, Cookie()] = None,
) -> dict[str, Any]:
    enforce_rate(f"refresh:{client_ip(request)}", 120)
    token = db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == hash_token(signoff_refresh or ""))
        .with_for_update()
    )
    if token is None or token.revoked_at or token.expires_at < utcnow():
        raise unauthorized("Your session has expired")
    if token.used_at and token.used_at < utcnow() - REUSE_GRACE:
        # A long-used token came back, so somebody has a copy. End every session of this sign-in.
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == token.family_id)
            .values(revoked_at=utcnow())
        )
        db.commit()
        raise unauthorized("Your session has expired")
    token.used_at = token.used_at or utcnow()
    user = db.get(User, token.user_id)
    assert user is not None
    return _session(db, response, user, token.family_id)


@router.post("/logout", status_code=204)
def logout(
    response: Response, db: Db, signoff_refresh: Annotated[str | None, Cookie()] = None
) -> None:
    token = db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(signoff_refresh or ""))
    )
    if token:
        db.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == token.family_id)
            .values(revoked_at=utcnow())
        )
        db.commit()
    response.delete_cookie(COOKIE, path=COOKIE_PATH)


@router.get("/me")
def me(user: CurrentUser) -> dict[str, Any]:
    return user_dict(user)


@router.post("/verify-email", status_code=204)
def verify_email(body: TokenBody, db: Db) -> None:
    user = _use_email_token(db, body.token, "verify")
    user.email_verified_at = utcnow()
    db.commit()


@router.post("/forgot-password", status_code=202)
def forgot_password(body: EmailBody, request: Request, db: Db) -> dict[str, str]:
    enforce_rate(f"forgot:{client_ip(request)}", 10, 3600)
    user = db.scalar(select(User).where(User.email == body.email))
    if user:
        link = _email_link(db, user, "reset", 1, "reset-password")
        db.commit()
        queue.send_email(user.email, "Reset your password", f"Choose a new password:\n\n{link}")
    # The same answer either way, so this cannot be used to find out who has an account.
    return {"message": "If that account exists, a reset link is on its way"}


@router.post("/reset-password", status_code=204)
def reset_password(body: ResetBody, db: Db) -> None:
    user = _use_email_token(db, body.token, "reset")
    user.password_hash = hash_password(body.password)
    user.email_verified_at = user.email_verified_at or utcnow()
    # Whoever knew the old password must not stay signed in.
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    db.commit()
