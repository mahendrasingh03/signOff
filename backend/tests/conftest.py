"""Tests run against real PostgreSQL and Redis, because the hard parts live there.

Only the language model, web search, page fetches and SMTP are replaced. The schema must exist:
run `alembic upgrade head && python -m app.setup_checkpoints` with the same DATABASE_URL.
"""

import os
import uuid
from collections.abc import Callable, Iterator
from typing import Any

os.environ["ENVIRONMENT"] = "test"
os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://signoff:signoff@localhost:5432/signoff_test"
)
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/9")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.deps import redis_client
from app.db import session_scope
from app.engine import graph, tools
from app.engine.demo_llm import DemoLLM
from app.engine.llm import LLMReply, LLMRequest
from app.engine.runner import run_execution
from app.engine.safe_http import Page
from app.main import app
from app.services import queue

if "test" not in os.environ["DATABASE_URL"]:
    raise RuntimeError("Tests erase all data: DATABASE_URL must name a test database")

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    redis_client.flushdb()
    with session_scope() as db:
        db.execute(text("TRUNCATE users, workspaces, checkpoints CASCADE"))
    yield


class Outbox:
    """Captures background work, so a test decides when (and whether) a worker runs."""

    def __init__(self) -> None:
        self.executions: list[uuid.UUID] = []
        self.documents: list[uuid.UUID] = []
        self.emails: list[tuple[str, str, str]] = []

    def work(self) -> None:
        while self.executions:
            run_execution(self.executions.pop(0))


@pytest.fixture(autouse=True)
def outbox(monkeypatch: pytest.MonkeyPatch) -> Outbox:
    box = Outbox()
    monkeypatch.setattr(queue, "run_execution", box.executions.append)
    monkeypatch.setattr(queue, "index_document", box.documents.append)
    monkeypatch.setattr(queue, "send_email", lambda *a: box.emails.append(a))
    monkeypatch.setattr(graph, "BACKOFF_SECONDS", 0.0)
    return box


class ScriptedLLM(DemoLLM):
    """The demo model, plus hooks to fail, reject or observe particular calls."""

    def __init__(self) -> None:
        self.calls: list[LLMRequest] = []
        self.hooks: dict[str, Callable[[LLMRequest], Any]] = {}

    def complete(self, request: LLMRequest) -> LLMReply:
        self.calls.append(request)
        reply = super().complete(request)
        if hook := self.hooks.get(request.purpose):
            answer = hook(request)
            if answer is not None:
                reply.text = answer
        return reply

    def count(self, purpose: str) -> int:
        return sum(c.purpose == purpose for c in self.calls)


@pytest.fixture(autouse=True)
def llm(monkeypatch: pytest.MonkeyPatch) -> ScriptedLLM:
    fake = ScriptedLLM()
    monkeypatch.setattr(graph, "get_llm", lambda: fake)
    monkeypatch.setattr("app.services.workflows.get_llm", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
def web(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """A tiny fake internet: search returns these pages, and read_url serves them."""
    pages = {
        "https://example.com/tea": "Green tea contains caffeine and antioxidants in moderate "
        "amounts. Tea leaves are dried soon after picking to keep their colour.",
        "https://example.com/coffee": "Coffee contains more caffeine than green tea in a typical "
        "cup. Coffee beans are roasted before they are ground and brewed.",
    }

    def search(query: str, timeout: float) -> list[tuple[str, str, str]]:
        return [(url.rsplit("/", 1)[1].title(), url, text[:80]) for url, text in pages.items()]

    def fetch(url: str, timeout: float) -> Page:
        return Page(url, "text/plain", pages[url].encode())

    monkeypatch.setattr(tools, "_search_wikipedia", search)
    monkeypatch.setattr(tools, "fetch", fetch)
    return pages


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    messages: list[tuple[str, str, str]] = []
    monkeypatch.setattr(graph, "send_email", lambda *a: messages.append(a))
    return messages


class Api:
    """A signed-in user working in one workspace."""

    def __init__(self, email: str, workspace_id: str | None = None, create: bool = True):
        self.http = TestClient(app)
        self.email = email
        body = {"email": email, "name": email.split("@")[0], "password": PASSWORD}
        assert self.http.post("/api/v1/auth/register", json=body).status_code == 201
        login = self.http.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
        self.token = login.json()["access_token"]
        self.user_id = login.json()["user"]["id"]
        self.workspace_id = workspace_id
        if create and not workspace_id:
            made = self.request("POST", "/workspaces", json={"name": f"{email} space"})
            self.workspace_id = made.json()["id"]

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = {"Authorization": f"Bearer {self.token}", **kwargs.pop("headers", {})}
        return self.http.request(method, f"/api/v1{path}", headers=headers, **kwargs)

    def ws(self, method: str, path: str, expect: int | None = None, **kwargs: Any) -> Any:
        response = self.request(method, f"/workspaces/{self.workspace_id}{path}", **kwargs)
        if expect is not None:
            assert response.status_code == expect, response.text
        return response

    def run(self, definition: dict[str, Any], name: str = "Test flow", **kwargs: Any) -> str:
        """Save a workflow, start it and return the execution id."""
        body = {"name": name, "definition": definition}
        workflow = self.ws("POST", "/workflows", 201, json=body).json()
        started = self.ws("POST", f"/workflows/{workflow['id']}/execute", 202, **kwargs)
        return started.json()["id"]

    def execution(self, execution_id: str) -> dict[str, Any]:
        return self.ws("GET", f"/executions/{execution_id}", 200).json()

    def approve(self, decision: str = "approve", comment: str | None = None) -> Any:
        item = self.ws("GET", "/approvals?pending=true", 200).json()["items"][0]
        return self.ws("POST", f"/approvals/{item['id']}/{decision}", json={"comment": comment})


@pytest.fixture
def api() -> Api:
    return Api("owner@example.com")


def node(id: str, type: str, depends_on: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    if type == "research":
        extra.setdefault("tools", ["web_search", "read_url"])
    return {"id": id, "type": type, "name": id.title(), "instructions": f"Do {id} about tea",
            "depends_on": depends_on or [], **extra}  # fmt: skip


def flow(*nodes: dict[str, Any], **limits: Any) -> dict[str, Any]:
    return {"goal": "Compare tea and coffee", "nodes": list(nodes), "limits": limits}


def report_flow(**limits: Any) -> dict[str, Any]:
    return flow(
        node("facts", "research"),
        node("more", "research"),
        node("compare", "analysis", ["facts", "more"]),
        node("report", "report", ["compare"]),
        node("check", "review", ["report"]),
        **limits,
    )


def email_flow() -> dict[str, Any]:
    return flow(
        node("facts", "research"),
        node("report", "report", ["facts"]),
        node("mail", "email", ["report"], email_to="sam@example.com"),
    )
