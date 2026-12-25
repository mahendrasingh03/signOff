import re
from datetime import timedelta

import pytest
from sqlalchemy import update

from app.config import DEV_SECRET, Settings
from app.db import session_scope
from app.models import RefreshToken, utcnow
from tests.conftest import PASSWORD, Api, Outbox


def token_from(outbox: Outbox, subject: str) -> str:
    body = next(b for _, s, b in reversed(outbox.emails) if subject in s)
    match = re.search(r"#token=(\S+)", body)
    assert match
    return match.group(1)


def test_wrong_password_and_unknown_email_look_the_same(api: Api) -> None:
    replies = [
        api.http.post("/api/v1/auth/login", json={"email": email, "password": "wrong password"})
        for email in (api.email, "nobody@example.com")
    ]
    assert [r.status_code for r in replies] == [401, 401]
    assert replies[0].json()["error"]["message"] == replies[1].json()["error"]["message"]


def test_validation_errors_never_repeat_the_password(api: Api) -> None:
    body = {"email": "a@example.com", "name": "A", "password": "hunter2"}
    reply = api.http.post("/api/v1/auth/register", json=body)
    assert reply.status_code == 422 and "hunter2" not in reply.text


def test_emails_are_unique_whatever_the_case(api: Api) -> None:
    body = {"email": "OWNER@example.com", "name": "A", "password": PASSWORD}
    assert api.http.post("/api/v1/auth/register", json=body).status_code == 409


def test_refresh_rotates_and_reuse_ends_the_whole_session(api: Api) -> None:
    stolen = api.http.cookies["signoff_refresh"]
    assert api.http.post("/api/v1/auth/refresh").status_code == 200
    current = api.http.cookies["signoff_refresh"]
    assert current != stolen

    def refresh_with(token: str) -> int:
        api.http.cookies.clear()
        header = {"Cookie": f"signoff_refresh={token}"}
        return api.http.post("/api/v1/auth/refresh", headers=header).status_code

    assert refresh_with(stolen) == 200, "two tabs refreshing together must both work"
    with session_scope() as db:
        db.execute(update(RefreshToken).values(used_at=utcnow() - timedelta(minutes=1)))
    assert refresh_with(stolen) == 401
    assert refresh_with(current) == 401, "the family must be revoked, not just the old token"


def test_refresh_cookie_is_protected(api: Api) -> None:
    login = {"email": api.email, "password": PASSWORD}
    cookie = api.http.post("/api/v1/auth/login", json=login).headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/api/v1/auth" in cookie


def test_logout_ends_the_session(api: Api) -> None:
    token = api.http.cookies["signoff_refresh"]
    assert api.http.post("/api/v1/auth/logout").status_code == 204
    header = {"Cookie": f"signoff_refresh={token}"}
    assert api.http.post("/api/v1/auth/refresh", headers=header).status_code == 401


def test_password_reset_works_once_and_signs_everyone_out(api: Api, outbox: Outbox) -> None:
    forgot = "/api/v1/auth/forgot-password"
    known = api.http.post(forgot, json={"email": api.email})
    unknown = api.http.post(forgot, json={"email": "nobody@example.com"})
    assert known.json() == unknown.json() and known.status_code == unknown.status_code == 202

    body = {"token": token_from(outbox, "Reset"), "password": "a brand new password"}
    assert api.http.post("/api/v1/auth/reset-password", json=body).status_code == 204
    assert api.http.post("/api/v1/auth/reset-password", json=body).status_code == 400
    assert api.http.post("/api/v1/auth/refresh").status_code == 401
    login = {"email": api.email, "password": "a brand new password"}
    assert api.http.post("/api/v1/auth/login", json=login).status_code == 200


def test_email_verification(api: Api, outbox: Outbox) -> None:
    token = token_from(outbox, "Confirm")
    assert api.http.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 204
    assert api.request("GET", "/auth/me").json()["email_verified"] is True


def test_login_is_rate_limited(api: Api) -> None:
    body = {"email": "victim@example.com", "password": "guess guess"}
    codes = [api.http.post("/api/v1/auth/login", json=body).status_code for _ in range(12)]
    assert codes[0] == 401 and codes[-1] == 429


def test_production_refuses_the_development_secret() -> None:
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(environment="production", jwt_secret=DEV_SECRET)
