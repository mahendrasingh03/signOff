"""A workspace's data is invisible to everyone outside it, and roles are enforced."""

import re

import pytest

from app.main import app
from tests.conftest import Api, Outbox, email_flow, report_flow


def join(owner: Api, outbox: Outbox, email: str, role: str) -> Api:
    owner.ws("POST", "/members", 201, json={"email": email, "role": role})
    match = re.search(r"#token=(\S+)", outbox.emails[-1][2])
    assert match
    member = Api(email, create=False)
    accepted = member.request("POST", "/invitations/accept", json={"token": match.group(1)})
    assert accepted.status_code == 200
    member.workspace_id = owner.workspace_id
    return member


def test_every_workspace_route_rejects_outsiders(api: Api) -> None:
    """Walks the route table, so a new route without the membership check fails this test."""
    outsider = Api("outsider@example.com")
    zero = "00000000-0000-0000-0000-000000000000"
    schema = app.openapi() if hasattr(app, "openapi") else None
    if schema:
        routes = [(m.upper(), p) for p, ms in schema["paths"].items() for m in ms]
    else:
        routes = [(m, r.path) for r in app.router.routes for m in getattr(r, "methods", ())]  # type: ignore[attr-defined]
    checked = 0
    for method, path in routes:
        if "{workspace_id}" not in path or method == "HEAD":
            continue
        url = path.replace("{workspace_id}", str(api.workspace_id))
        url = re.sub(r"{\w+}", zero, url).removeprefix("/api/v1")
        assert outsider.request(method, url, json={}).status_code in (404, 422), (method, path)
        anonymous = api.http.request(method, f"/api/v1{url}", json={})
        assert anonymous.status_code in (401, 422), (method, path)
        checked += 1
    assert checked > 35


def test_rows_of_another_workspace_look_missing(api: Api, outbox: Outbox, sent: list) -> None:
    execution_id = api.run(email_flow())
    outbox.work()
    workflow_id = api.execution(execution_id)["workflow_id"]
    approval_id = api.ws("GET", "/approvals", 200).json()["items"][0]["id"]
    other = Api("other@example.com")
    for method, path in (
        ("GET", f"/workflows/{workflow_id}"),
        ("DELETE", f"/workflows/{workflow_id}"),
        ("POST", f"/workflows/{workflow_id}/execute"),
        ("GET", f"/executions/{execution_id}"),
        ("GET", f"/executions/{execution_id}/stream"),
        ("GET", f"/executions/{execution_id}/report.pdf"),
        ("POST", f"/executions/{execution_id}/cancel"),
    ):
        assert other.ws(method, path).status_code == 404, path
    other.ws("POST", f"/approvals/{approval_id}/approve", 404, json={})
    assert other.ws("GET", "/executions", 200).json()["total"] == 0


@pytest.mark.parametrize(
    ("role", "write", "admin"), [("VIEWER", 403, 403), ("MEMBER", 201, 403), ("ADMIN", 201, 201)]
)
def test_roles(api: Api, outbox: Outbox, role: str, write: int, admin: int) -> None:
    member = join(api, outbox, "colleague@example.com", role)
    member.ws("GET", "/workflows", 200)
    member.ws("POST", "/workflows", write, json={"name": "x", "definition": report_flow()})
    member.ws("POST", "/api-keys", admin, json={"name": "ci"})


def test_viewers_cannot_approve(api: Api, outbox: Outbox, sent: list) -> None:
    api.run(email_flow())
    outbox.work()
    viewer = join(api, outbox, "viewer@example.com", "VIEWER")
    assert viewer.approve().status_code == 403


def test_admins_cannot_touch_the_owner_or_each_other(api: Api, outbox: Outbox) -> None:
    admin = join(api, outbox, "admin@example.com", "ADMIN")
    peer = join(api, outbox, "peer@example.com", "ADMIN")
    for target in (api.user_id, peer.user_id):
        admin.ws("DELETE", f"/members/{target}", 403)
        admin.ws("PATCH", f"/members/{target}", 403, json={"role": "VIEWER"})


def test_removed_member_loses_access_at_once(api: Api, outbox: Outbox) -> None:
    member = join(api, outbox, "leaver@example.com", "MEMBER")
    api.ws("DELETE", f"/members/{member.user_id}", 204)
    member.ws("GET", "/workflows", 404)


def test_invitation_only_works_for_the_invited_address(api: Api, outbox: Outbox) -> None:
    api.ws("POST", "/members", 201, json={"email": "invited@example.com", "role": "MEMBER"})
    match = re.search(r"#token=(\S+)", outbox.emails[-1][2])
    assert match
    stranger = Api("stranger@example.com", create=False)
    reply = stranger.request("POST", "/invitations/accept", json={"token": match.group(1)})
    assert reply.status_code == 403


def test_api_keys_can_run_work_but_not_approve_it(api: Api, outbox: Outbox, sent: list) -> None:
    created = api.ws("POST", "/api-keys", 201, json={"name": "ci"}).json()
    listed = api.ws("GET", "/api-keys", 200).json()
    assert "key" not in listed[0], "the secret is shown only once"

    robot = Api("robot-owner@example.com")
    robot.token, robot.workspace_id = created["key"], api.workspace_id
    robot.run(email_flow())
    outbox.work()
    assert robot.approve().status_code == 403
    assert robot.request("GET", "/workspaces").status_code == 403
    robot.ws("GET", "/api-keys", 403)

    api.ws("DELETE", f"/api-keys/{created['id']}", 204)
    robot.ws("GET", "/workflows", 401)
