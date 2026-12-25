"""The workflow definition: declarative data only, never executable instructions."""

import re
from graphlib import CycleError, TopologicalSorter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

NodeType = Literal["research", "analysis", "report", "review", "approval", "email"]

# The most each node type may ever use. Agent and node settings can only narrow this.
TOOLS_BY_TYPE: dict[str, tuple[str, ...]] = {
    "research": ("web_search", "read_url", "search_knowledge", "calculator"),
    "analysis": ("calculator", "search_knowledge"),
    "report": (),
    "review": (),
    "approval": (),
    "email": (),
}
GATES = ("review", "approval")
EMAIL_PATTERN = r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Position(Strict):
    x: float
    y: float


class NodeSpec(Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    type: NodeType
    name: str = Field(min_length=1, max_length=80)
    instructions: str = Field(default="", max_length=4000)
    depends_on: list[str] = Field(default_factory=list, max_length=20)
    # Which outcome of an upstream review or approval lets this node run.
    when: Literal["approved", "rejected", "always"] = "approved"
    tools: list[str] = Field(default_factory=list, max_length=10)
    max_retries: int = Field(default=2, ge=0, le=5)
    timeout_seconds: int = Field(default=180, ge=10, le=900)
    email_to: str | None = Field(default=None, max_length=254)
    position: Position | None = None


class Limits(Strict):
    max_tokens: int = Field(default=200_000, ge=1_000, le=2_000_000)
    timeout_seconds: int = Field(default=1_200, ge=30, le=7_200)
    max_revisions: int = Field(default=1, ge=0, le=5)


class WorkflowDefinition(Strict):
    goal: str = Field(min_length=3, max_length=4000)
    nodes: list[NodeSpec] = Field(min_length=1, max_length=20)
    limits: Limits = Field(default_factory=Limits)

    def node(self, node_id: str) -> NodeSpec:
        return next(n for n in self.nodes if n.id == node_id)

    def order(self) -> list[str]:
        return list(TopologicalSorter({n.id: n.depends_on for n in self.nodes}).static_order())

    def descendants(self, node_id: str) -> set[str]:
        found: set[str] = set()
        for candidate in self.order():
            if any(d == node_id or d in found for d in self.node(candidate).depends_on):
                found.add(candidate)
        return found


class Problem(BaseModel):
    node_id: str | None
    message: str


def find_problems(definition: WorkflowDefinition) -> list[Problem]:
    """Checks that need the whole graph. An empty list means the workflow can run."""
    problems: list[Problem] = []
    by_id = {n.id: n for n in definition.nodes}
    if len(by_id) != len(definition.nodes):
        return [Problem(node_id=None, message="Step ids must be unique")]

    for node in definition.nodes:

        def add(message: str, node_id: str = node.id) -> None:
            problems.append(Problem(node_id=node_id, message=message))

        for missing in [d for d in node.depends_on if d not in by_id]:
            add(f"Depends on '{missing}', which does not exist")
        parents = [by_id[d] for d in node.depends_on if d in by_id]
        for tool in node.tools:
            if tool not in TOOLS_BY_TYPE[node.type]:
                add(f"A {node.type} step cannot use the tool '{tool}'")
        if node.type == "research" and not node.tools:
            add("A research step needs at least one tool")
        if node.type == "review" and (
            not parents or any(p.type not in ("analysis", "report") for p in parents)
        ):
            add("A review step must directly follow analysis or report steps, and nothing else")
        if node.type in ("approval", "email", "analysis") and not parents:
            add(f"A step of type {node.type} needs at least one step before it")
        if node.type == "email" and not re.match(EMAIL_PATTERN, node.email_to or ""):
            add("An email step needs one valid recipient address")
        if node.type != "email" and node.email_to:
            add("Only email steps can have a recipient")
        if node.when == "rejected" and not any(p.type in GATES for p in parents):
            add("'Run when rejected' needs a review or approval step directly before it")

    if not problems:
        try:
            definition.order()
        except CycleError as error:
            cycle = " → ".join(error.args[1])
            problems.append(Problem(node_id=None, message=f"The steps form a loop: {cycle}"))
    return problems
