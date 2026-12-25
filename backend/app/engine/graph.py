"""Runs any workflow definition on one fixed LangGraph graph.

    START -> schedule -> (one run_node per ready step, in parallel) -> schedule -> ... -> END

`schedule` works out which steps are ready; LangGraph runs them concurrently and saves a
checkpoint after every round. Keeping the graph fixed and the workflow as data means a reviewer
can send work back without the graph itself needing cycles wired for each workflow.

Pauses and approvals are LangGraph interrupts. A node restarts from its first line after an
interrupt, so everything before `interrupt()` here is safe to repeat.
"""

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from operator import or_
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import session_scope
from app.engine.agents import AGENTS, NodeRun, draft_email, effective_tools
from app.engine.definition import GATES, NodeSpec, WorkflowDefinition
from app.engine.llm import LLMError, LLMReply, LLMRequest, get_llm
from app.engine.tools import ToolContext
from app.models import Approval, Execution, ExecutionTask, OutboundEmail, utcnow
from app.services.events import log_event
from app.services.knowledge import recall
from app.services.mail import NotSent, send_email
from app.services.usage import check_workspace_budget, record_usage, tokens_used

logger = logging.getLogger("signoff.engine")
HUMAN_STEPS = ("approval", "email")
BACKOFF_SECONDS = 1.0


class StopRun(Exception):
    """Ends the run at once. Never retried inside the engine."""


class Cancelled(StopRun):
    pass


class LeaseLost(StopRun):
    """Another worker owns this execution now, so this one must not write any more."""


class RunFailed(StopRun):
    pass


@dataclass
class RunContext:
    execution_id: uuid.UUID
    workspace_id: uuid.UUID
    definition: WorkflowDefinition
    agents: dict[str, dict[str, Any]]
    deadline: float
    lease_lost: threading.Event = field(default_factory=threading.Event)

    def control(self) -> str | None:
        """Raise if this run must stop; otherwise return the pending control request."""
        if self.lease_lost.is_set():
            raise LeaseLost("The worker lost its claim on this execution")
        with session_scope() as db:
            control = db.scalar(select(Execution.control).where(Execution.id == self.execution_id))
        if control == "cancel":
            raise Cancelled("Cancelled by a user")
        if time.monotonic() > self.deadline:
            limit = self.definition.limits.timeout_seconds
            raise RunFailed(f"The execution passed its time limit of {limit} seconds")
        return control


def merge_results(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Parallel steps add their own keys. None removes a result, so the step runs again."""
    return {k: v for k, v in {**old, **new}.items() if v is not None}


class State(TypedDict):
    results: Annotated[dict[str, Any], merge_results]
    revisions: Annotated[dict[str, int], or_]
    feedback: Annotated[dict[str, str], or_]
    ready: list[str]


INITIAL_STATE: State = {"results": {}, "revisions": {}, "feedback": {}, "ready": []}


def next_steps(definition: WorkflowDefinition, state: State) -> State:
    """Pure scheduling decision: what to redo, what to skip and what to run now."""
    results, revisions = dict(state["results"]), dict(state["revisions"])
    changes: dict[str, Any] = {}
    feedback: dict[str, str] = {}

    # 1. A rejected review sends its target, and all that was built on it, back for correction.
    for node in definition.nodes:
        result = results.get(node.id)
        if node.type != "review" or not result or result.get("outcome") != "rejected":
            continue
        if revisions.get(node.id, 0) >= definition.limits.max_revisions:
            continue  # out of corrections: the rejection stands
        redo = set(node.depends_on)
        for target in node.depends_on:
            feedback[target] = result["text"]
            redo |= definition.descendants(target)
        for node_id in redo & results.keys():
            del results[node_id]
            changes[node_id] = None
            revisions[node_id] = revisions.get(node_id, 0) + 1

    # 2. Skip steps whose condition failed, then collect the steps that can start.
    ready: list[NodeSpec] = []
    for node_id in definition.order():
        node = definition.node(node_id)
        if node_id in results or any(d not in results for d in node.depends_on):
            continue
        if _should_run(definition, node, results):
            ready.append(node)
        else:
            changes[node_id] = {"status": "SKIPPED", "text": "", "sources": []}
            results[node_id] = changes[node_id]

    # 3. People are asked one question at a time, once no agent work is left to do.
    automatic = [n.id for n in ready if n.type not in HUMAN_STEPS]
    chosen = automatic or [n.id for n in ready][:1]
    return {"results": changes, "revisions": revisions, "feedback": feedback, "ready": chosen}


def _should_run(definition: WorkflowDefinition, node: NodeSpec, results: dict[str, Any]) -> bool:
    if node.when == "always":
        return True
    parents = [(definition.node(d), results[d]) for d in node.depends_on]
    if any(result["status"] == "SKIPPED" for _, result in parents):
        return False
    outcomes = [result["outcome"] for parent, result in parents if parent.type in GATES]
    if node.when == "rejected":
        return "rejected" in outcomes
    return "rejected" not in outcomes


def build_graph(ctx: RunContext, checkpointer: BaseCheckpointSaver) -> Any:
    def schedule(state: State) -> State:
        while ctx.control() == "pause":
            interrupt({"kind": "pause"})
        return next_steps(ctx.definition, state)

    def fan_out(state: State) -> list[Send] | str:
        if not state["ready"]:
            return END
        return [
            Send(
                "run_node",
                {
                    "node_id": node_id,
                    "revision": state["revisions"].get(node_id, 0),
                    "feedback": state["feedback"].get(node_id),
                    "inputs": {
                        d: state["results"][d] for d in ctx.definition.node(node_id).depends_on
                    },
                },
            )
            for node_id in state["ready"]
        ]

    def run_node(task: dict[str, Any]) -> dict[str, Any]:
        return {"results": {task["node_id"]: execute_node(ctx, task)}}

    graph = StateGraph(State)
    graph.add_node("schedule", schedule)
    graph.add_node("run_node", run_node)
    graph.add_edge(START, "schedule")
    graph.add_conditional_edges("schedule", fan_out, ["run_node", END])
    graph.add_edge("run_node", "schedule")
    return graph.compile(checkpointer=checkpointer)


# --- One step -----------------------------------------------------------------------------


def execute_node(ctx: RunContext, task: dict[str, Any]) -> dict[str, Any]:
    node = ctx.definition.node(task["node_id"])
    ctx.control()
    done = _begin(ctx, node, task["revision"])
    if done is not None:
        return done  # finished before a crash, but after the last checkpoint
    if node.type in HUMAN_STEPS:
        return _human_step(ctx, node, task)
    output = _with_retries(ctx, node, task, AGENTS[node.type])
    return _finish(ctx, node, task["revision"], output)


def _find_task(db: Any, ctx: RunContext, node_id: str, revision: int) -> ExecutionTask | None:
    return db.scalar(
        select(ExecutionTask).where(
            ExecutionTask.execution_id == ctx.execution_id,
            ExecutionTask.node_id == node_id,
            ExecutionTask.revision == revision,
        )
    )


def _begin(ctx: RunContext, node: NodeSpec, revision: int) -> dict[str, Any] | None:
    with session_scope() as db:
        row = _find_task(db, ctx, node.id, revision)
        if row and row.status == "COMPLETED":
            return row.output
        if row is None:
            row = ExecutionTask(
                execution_id=ctx.execution_id, node_id=node.id, revision=revision,
                type=node.type, name=node.name, status="RUNNING", started_at=utcnow(),
            )  # fmt: skip
            db.add(row)
            note = f" (correction {revision})" if revision else ""
            log_event(db, ctx.execution_id, "task.started", f"{node.name} started{note}", node.id)
        elif row.status == "FAILED":
            row.status, row.error, row.finished_at = "RUNNING", None, None
            log_event(db, ctx.execution_id, "task.started", f"{node.name} started again", node.id)
    return None


def _finish(
    ctx: RunContext, node: NodeSpec, revision: int, output: dict[str, Any]
) -> dict[str, Any]:
    output = {**output, "status": "COMPLETED", "name": node.name}
    with session_scope() as db:
        row = _find_task(db, ctx, node.id, revision)
        assert row is not None
        row.status, row.output, row.finished_at, row.error = "COMPLETED", output, utcnow(), None
        outcome = f": {output['outcome']}" if output.get("outcome") else ""
        log_event(db, ctx.execution_id, "task.completed", f"{node.name} finished{outcome}", node.id)
    return output


def _with_retries(ctx: RunContext, node: NodeSpec, task: dict[str, Any], agent: Any) -> Any:
    """Run an agent. Failures are retried with growing pauses, up to the step's own limit."""
    for attempt in range(1, node.max_retries + 2):
        ctx.control()
        with session_scope() as db:
            row = _find_task(db, ctx, node.id, task["revision"])
            assert row is not None
            row.attempts += 1
        try:
            return agent(_node_run(ctx, node, task))
        except StopRun:
            raise
        # Any other error, bugs included, fails this step visibly instead of the whole worker.
        except Exception as error:
            known = isinstance(error, LLMError)
            message = str(error) if known else f"Unexpected error ({type(error).__name__})"
            if not known:
                logger.exception("Step %s failed unexpectedly", node.id)
            final = attempt > node.max_retries or (known and not error.retryable)  # type: ignore[attr-defined]
            with session_scope() as db:
                row = _find_task(db, ctx, node.id, task["revision"])
                assert row is not None
                row.error = message
                if final:
                    row.status, row.finished_at = "FAILED", utcnow()
                log_event(
                    db, ctx.execution_id, "task.failed" if final else "task.retrying",
                    f"{node.name}: {message}", node.id, "error" if final else "warning",
                )  # fmt: skip
            if final:
                raise RunFailed(f"{node.name}: {message}") from error
            time.sleep(BACKOFF_SECONDS * 2 ** (attempt - 1))
    raise AssertionError("unreachable")


def _node_run(ctx: RunContext, node: NodeSpec, task: dict[str, Any]) -> NodeRun:
    agent = ctx.agents[node.type]
    deadline = min(ctx.deadline, time.monotonic() + node.timeout_seconds)

    def remaining() -> float:
        left = deadline - time.monotonic()
        if left <= 0:
            raise LLMError(f"The step passed its time limit of {node.timeout_seconds} seconds")
        return left

    def ask(request: LLMRequest) -> LLMReply:
        ctx.control()
        limit = ctx.definition.limits.max_tokens
        with session_scope() as db:
            # Parallel steps can each pass this check, so a run may overshoot by a few calls.
            if tokens_used(db, ctx.execution_id) >= limit:
                raise RunFailed(f"The execution reached its limit of {limit:,} tokens")
            if problem := check_workspace_budget(db, ctx.workspace_id):
                raise RunFailed(problem)
        request.model = agent["model"]
        request.timeout = remaining()
        reply = get_llm().complete(request)
        with session_scope() as db:
            record_usage(db, ctx.workspace_id, reply, node.type, ctx.execution_id, node.id)
        return reply

    inputs = [r for r in task["inputs"].values() if r["status"] == "COMPLETED"]
    sources: dict[str, dict[str, Any]] = {}
    for item in _upstream_sources(ctx, node.id):
        sources[item["id"]] = item
    with session_scope() as db:
        memories = recall(db, ctx.workspace_id, f"{ctx.definition.goal} {node.instructions}")
    number = [n.id for n in ctx.definition.nodes].index(node.id) + 1
    urls = {w.rstrip(".,;)") for w in f"{ctx.definition.goal} {node.instructions}".split()}
    return NodeRun(
        node=node,
        goal=ctx.definition.goal,
        instructions=agent["instructions"],
        model=agent["model"],
        allowed_tools=effective_tools(node, agent["tools"]),
        inputs=inputs,
        memories=memories,
        feedback=task["feedback"],
        sources=list(sources.values()),
        ask=ask,
        tool_context=ToolContext(
            workspace_id=ctx.workspace_id,
            execution_id=ctx.execution_id,
            node_id=node.id,
            allowed=effective_tools(node, agent["tools"]),
            source_prefix=f"S{number}",
            remaining=remaining,
            readable_urls={u for u in urls if u.startswith(("http://", "https://"))},
        ),
    )


def _upstream_sources(ctx: RunContext, node_id: str) -> list[dict[str, Any]]:
    """Every source collected by any step that leads to this one."""
    ancestors, stack = set(), list(ctx.definition.node(node_id).depends_on)
    while stack:
        current = stack.pop()
        if current not in ancestors:
            ancestors.add(current)
            stack += ctx.definition.node(current).depends_on
    with session_scope() as db:
        rows = db.scalars(
            select(ExecutionTask)
            .where(
                ExecutionTask.execution_id == ctx.execution_id,
                ExecutionTask.status == "COMPLETED",
            )
            .order_by(ExecutionTask.revision)
        ).all()
        latest = {row.node_id: row.output or {} for row in rows if row.node_id in ancestors}
    return [s for output in latest.values() for s in output.get("sources", [])]


# --- Steps that involve a person ----------------------------------------------------------


def _human_step(ctx: RunContext, node: NodeSpec, task: dict[str, Any]) -> dict[str, Any]:
    approval = _find_approval(ctx, node.id, task["revision"])
    if approval is None:
        approval = _request_approval(ctx, node, task)
    while approval.status == "PENDING":
        # The database holds the decision. The resume value is only a wake-up call.
        interrupt({"kind": "approval"})
        approval = _find_approval(ctx, node.id, task["revision"])
        assert approval is not None

    approved = approval.status == "APPROVED"
    comment = f" Comment: {approval.comment}" if approval.comment else ""
    outcome = "approved" if approved else "rejected"
    if node.type == "approval":
        # Hand the reviewed text on, so the next step works from what the person saw.
        text = approval.payload["content"] if approved else f"Rejected.{comment}"
        output = {"text": text, "sources": [], "outcome": outcome}
    else:
        if approved:
            _deliver_email(ctx, node, task["revision"], approval)
        sent = f"Email sent to {approval.payload['to']}." if approved else "Email not sent."
        output = {"text": sent + comment, "sources": []}
    return _finish(ctx, node, task["revision"], output)


def _find_approval(ctx: RunContext, node_id: str, revision: int) -> Approval | None:
    with session_scope() as db:
        return db.scalar(
            select(Approval).where(
                Approval.execution_id == ctx.execution_id,
                Approval.node_id == node_id,
                Approval.revision == revision,
            )
        )


def _request_approval(ctx: RunContext, node: NodeSpec, task: dict[str, Any]) -> Approval:
    if node.type == "email":
        draft = _with_retries(ctx, node, task, draft_email)
        payload = {"kind": "email", "to": node.email_to, "subject": draft.subject,
                   "body": draft.body}  # fmt: skip
    else:
        texts = [r["text"] for r in task["inputs"].values() if r["text"]]
        payload = {"kind": "content", "content": "\n\n".join(texts)}
    with session_scope() as db:
        approval = Approval(
            workspace_id=ctx.workspace_id,
            execution_id=ctx.execution_id,
            node_id=node.id,
            revision=task["revision"],
            title=node.name,
            payload=payload,
            status="PENDING",
            expires_at=utcnow() + timedelta(hours=get_settings().approval_timeout_hours),
        )
        db.add(approval)
        row = _find_task(db, ctx, node.id, task["revision"])
        assert row is not None
        row.status = "WAITING"
        log_event(
            db, ctx.execution_id, "approval.requested", f"{node.name} needs a decision", node.id
        )
    return approval


def _deliver_email(ctx: RunContext, node: NodeSpec, revision: int, approval: Approval) -> None:
    """Send at most once. SMTP has no idempotency key, so an unclear result is not retried."""
    try:
        with session_scope() as db:
            db.add(OutboundEmail(approval_id=approval.id, status="SENDING"))
    except IntegrityError:
        with session_scope() as db:
            record = db.scalar(
                select(OutboundEmail)
                .where(OutboundEmail.approval_id == approval.id)
                .with_for_update()
            )
            assert record is not None
            if record.status == "SENT":
                return
            if record.status == "SENDING":
                _fail_task(
                    ctx, node, revision,
                    "An earlier attempt stopped while sending. Check whether the email arrived; "
                    "it will not be sent again automatically.",
                )  # fmt: skip
            record.status = "SENDING"

    payload = approval.payload
    error: str | None = None
    try:
        send_email(payload["to"], payload["subject"], payload["body"])
        status = "SENT"
    except NotSent as problem:
        status, error = "FAILED", str(problem)
    with session_scope() as db:
        record = db.scalar(select(OutboundEmail).where(OutboundEmail.approval_id == approval.id))
        assert record is not None
        record.status = status
    if error:
        _fail_task(ctx, node, revision, error)


def _fail_task(ctx: RunContext, node: NodeSpec, revision: int, message: str) -> None:
    with session_scope() as db:
        row = _find_task(db, ctx, node.id, revision)
        assert row is not None
        row.status, row.error, row.finished_at = "FAILED", message, utcnow()
        log_event(db, ctx.execution_id, "task.failed", f"{node.name}: {message}", node.id, "error")
    raise RunFailed(f"{node.name}: {message}")
