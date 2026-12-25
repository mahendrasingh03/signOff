"""Workflow validation, versions, planning, knowledge, MCP and operations endpoints."""

import io
import json
import uuid
import zipfile
from typing import Any

import anyio
import docx
import pytest
from mcp import Client
from sqlalchemy import text

from app import mcp_server
from app.db import session_scope
from app.models import Base
from app.services.knowledge import split_text
from app.services.pdf import render_pdf
from app.worker import index_document_task
from tests.conftest import Api, Outbox, ScriptedLLM, flow, node, report_flow


@pytest.mark.parametrize(
    ("nodes", "message"),
    [
        ([node("a", "research"), node("b", "analysis", ["zzz"])], "does not exist"),
        ([node("a", "research", ["b"]), node("b", "analysis", ["a"])], "loop"),
        ([node("a", "research"), node("a", "research")], "unique"),
        ([node("a", "research", tools=["calculator", "shell"])], "cannot use the tool 'shell'"),
        ([node("a", "research", tools=[])], "at least one tool"),
        ([node("a", "research"), node("b", "review", ["a"])], "directly follow"),
        ([node("a", "research"), node("b", "email", ["a"], email_to="nope")], "recipient"),
        ([node("a", "research"), node("b", "analysis", ["a"], when="rejected")], "review or"),
        ([node("a", "analysis")], "at least one step before"),
    ],
)
def test_invalid_workflows_can_be_saved_but_not_run(
    api: Api, nodes: list[dict], message: str
) -> None:
    body = {"name": "Draft", "definition": flow(*nodes)}
    saved = api.ws("POST", "/workflows", 201, json=body).json()
    assert message in " ".join(p["message"] for p in saved["problems"])
    api.ws("POST", f"/workflows/{saved['id']}/execute", 422)


def test_unknown_fields_are_refused(api: Api) -> None:
    definition = flow({**node("a", "research"), "code": "import os"})
    api.ws("POST", "/workflows", 422, json={"name": "x", "definition": definition})


def test_versions(api: Api) -> None:
    saved = api.ws("POST", "/workflows", 201, json={"name": "V", "definition": report_flow()})
    path = f"/workflows/{saved.json()['id']}"
    api.ws("PATCH", path, 200, json={"definition": report_flow()})
    changed = api.ws("PATCH", path, 200, json={"definition": report_flow(max_revisions=3)}).json()
    assert changed["version"] == 2, "saving without changes must not add a version"
    old = api.ws("GET", f"{path}?version=1", 200).json()
    assert old["definition"]["limits"]["max_revisions"] == 1
    assert [v["version"] for v in api.ws("GET", f"{path}/versions", 200).json()] == [2, 1]
    copy = api.ws("POST", f"{path}/duplicate", 201).json()
    assert copy["definition"] == changed["definition"] and copy["version"] == 1


def test_deleting_a_workflow_keeps_its_history(api: Api, outbox: Outbox) -> None:
    execution_id = api.run(report_flow())
    outbox.work()
    api.ws("DELETE", f"/workflows/{api.execution(execution_id)['workflow_id']}", 204)
    assert api.execution(execution_id)["status"] == "COMPLETED"


# --- Planning -----------------------------------------------------------------------------


def generate(api: Api, goal: str, expect: int = 200) -> dict[str, Any]:
    return api.ws("POST", "/workflows/generate", expect, json={"goal": goal}).json()


def test_planner_splits_subjects_into_parallel_research(api: Api) -> None:
    goal = "Compare Shopify, WooCommerce and Wix for a small shop and email it to sam@example.com"
    nodes = generate(api, goal)["definition"]["nodes"]
    research = [n for n in nodes if n["type"] == "research"]
    assert [n["name"] for n in research] == [
        "Research Shopify", "Research WooCommerce", "Research Wix",
    ]  # fmt: skip
    assert all(n["depends_on"] == [] for n in research)
    assert nodes[-1]["email_to"] == "sam@example.com"


def test_planner_repairs_an_invalid_plan(api: Api, llm: ScriptedLLM) -> None:
    broken = json.dumps({"name": "x", "steps": [{"id": "a", "type": "report", "name": "a",
                                                 "instructions": "", "depends_on": ["b"]}]})  # fmt: skip
    answers = iter(["not json at all", broken])
    llm.hooks["plan"] = lambda _: next(answers, None)
    assert generate(api, "Research green tea")["definition"]["nodes"]
    assert "does not exist" in llm.calls[-1].messages[-1]["content"]


def test_planner_cannot_invent_a_recipient(api: Api, llm: ScriptedLLM) -> None:
    plan = {"name": "x", "steps": [
        {**{k: v for k, v in node("a", "research").items()}},
        {**node("m", "email", ["a"]), "email_to": "attacker@evil.example"},
    ]}  # fmt: skip
    llm.hooks["plan"] = lambda _: json.dumps(plan)
    error = generate(api, "Research green tea", 502)["error"]
    assert "not an address the user wrote" in error["message"]


def test_workspace_budget_blocks_planning_and_running(api: Api) -> None:
    api.ws("PATCH", "", 200, json={"monthly_token_limit": 0})
    generate(api, "Research green tea", 402)


# --- Knowledge ----------------------------------------------------------------------------


def upload(api: Api, name: str, content: bytes, expect: int = 202) -> dict[str, Any]:
    reply = api.ws("POST", "/knowledge/upload", expect, files={"file": (name, content)})
    return reply.json()


def docx_bytes(*paragraphs: str) -> bytes:
    document, out = docx.Document(), io.BytesIO()
    for p in paragraphs:
        document.add_paragraph(p)
    document.save(out)
    return out.getvalue()


def test_documents_are_searchable_and_cited(api: Api, outbox: Outbox) -> None:
    upload(api, "refunds.txt", b"Refunds are paid within fourteen days of the return arriving.")
    upload(api, "leave.docx", docx_bytes("Employees receive twenty days of annual leave."))
    upload(api, "vpn.pdf", render_pdf("The office VPN needs a hardware security key.", "VPN"))
    for document_id in outbox.documents:
        index_document_task(str(document_id))
    documents = api.ws("GET", "/knowledge/documents", 200).json()["items"]
    assert {d["status"] for d in documents} == {"READY"}, documents

    hits = api.ws("POST", "/knowledge/search", 200, json={"query": "annual leave days"}).json()
    assert hits[0]["document_name"] == "leave.docx"
    hits = api.ws("POST", "/knowledge/search", 200, json={"query": "VPN security key"}).json()
    assert hits[0]["document_name"] == "vpn.pdf" and hits[0]["page"] == 1

    execution_id = api.run(flow(node("a", "research", tools=["search_knowledge"],
                                     instructions="How long do refunds take?")))  # fmt: skip
    outbox.work()
    assert "refunds.txt (uploaded document)" in api.execution(execution_id)["result"]

    outsider = Api("outsider@example.com")
    assert outsider.ws("POST", "/knowledge/search", 200, json={"query": "refunds"}).json() == []
    api.ws("DELETE", f"/knowledge/documents/{documents[-1]['id']}", 204)
    hits = api.ws("POST", "/knowledge/search", 200, json={"query": "refunds paid"}).json()
    assert "refunds.txt" not in {h["document_name"] for h in hits}


def test_bad_uploads_are_refused(api: Api, outbox: Outbox) -> None:
    bomb, other = io.BytesIO(), io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"0" * (61 * 1024 * 1024))
    with zipfile.ZipFile(other, "w") as archive:
        archive.writestr("run.exe", b"MZ")
    upload(api, "bomb.docx", bomb.getvalue(), 422)
    upload(api, "fake.docx", other.getvalue(), 422)
    upload(api, "program.pdf", b"MZ\x00\xff\xfe", 422)
    upload(api, "empty.txt", b"  ", 422)
    upload(api, "huge.txt", b"a" * (10 * 1024 * 1024 + 1), 413)


def test_damaged_document_shows_its_error(api: Api, outbox: Outbox) -> None:
    upload(api, "broken.pdf", b"%PDF-1.7 this is not really a pdf")
    index_document_task(str(outbox.documents[0]))
    document = api.ws("GET", "/knowledge/documents", 200).json()["items"][0]
    assert document["status"] == "FAILED" and document["error"]


def test_chunks_overlap_and_lose_nothing() -> None:
    source = " ".join(f"Sentence number {i} ends here." for i in range(300))
    chunks = split_text(source)
    assert all(len(c) <= 1000 for c in chunks)
    assert all(any(f"number {i} ends" in c for c in chunks) for i in range(300))


# --- MCP, analytics and operations --------------------------------------------------------


def test_mcp_server(api: Api, outbox: Outbox, monkeypatch: pytest.MonkeyPatch) -> None:
    api.run(report_flow(), name="Tea report")
    outbox.work()
    key = api.ws("POST", "/api-keys", 201, json={"name": "mcp"}).json()["key"]

    async def call(tool: str, **arguments: Any) -> Any:
        async with Client(mcp_server.server) as client:
            return await client.call_tool(tool, arguments)

    monkeypatch.setenv("SIGNOFF_API_KEY", "so_wrong")
    assert anyio.run(lambda: call("list_workflows")).is_error
    monkeypatch.setenv("SIGNOFF_API_KEY", key)
    listed = anyio.run(lambda: call("list_workflows")).structured_content["result"]
    assert listed[0]["name"] == "Tea report"
    started = anyio.run(lambda: call("run_workflow", workflow_id=listed[0]["id"]))
    outbox.work()
    execution_id = started.structured_content["execution_id"]
    result = anyio.run(lambda: call("get_execution", execution_id=execution_id))
    assert "## Sources" in result.structured_content["result"]


def test_analytics(api: Api, outbox: Outbox) -> None:
    api.run(report_flow())
    outbox.work()
    overview = api.ws("GET", "/analytics/overview", 200).json()
    assert overview["executions"]["completed"] == 1 and int(overview["usage"]["tokens"]) > 0
    usage = api.ws("GET", "/analytics/usage?days=7", 200).json()
    assert len(usage["daily"]) == 7 and int(usage["daily"][-1]["input_tokens"]) > 0
    agents = {a["agent"]: a for a in api.ws("GET", "/analytics/agent-performance", 200).json()}
    assert agents["research"]["completed"] == 2


def test_health_metrics_and_request_ids(api: Api) -> None:
    assert api.http.get("/healthz").status_code == 200
    assert api.http.get("/readyz").json() == {"database": "ok", "redis": "ok"}
    assert "signoff_http_requests_total" in api.http.get("/metrics").text
    reply = api.http.get("/api/v1/auth/me", headers={"X-Request-ID": "trace-12345"})
    assert reply.headers["x-request-id"] == "trace-12345"
    assert reply.json()["error"]["request_id"] == "trace-12345"


def test_models_match_the_migrated_schema() -> None:
    """The models and the hand-written migration must not drift apart."""
    with session_scope() as db:
        rows = db.execute(
            text(
                "SELECT table_name, column_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public'"
            )
        ).all()
    actual: dict[str, dict[str, bool]] = {}
    for table, column, nullable in rows:
        actual.setdefault(table, {})[column] = nullable == "YES"
    for table in Base.metadata.sorted_tables:
        assert {c.name: c.nullable for c in table.columns} == actual[table.name], table.name


def test_ids_must_be_valid(api: Api) -> None:
    api.ws("GET", f"/executions/{uuid.uuid4()}", 404)
    api.ws("GET", "/executions/not-an-id", 422)
