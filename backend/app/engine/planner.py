"""The orchestrator's planning half: natural language in, validated workflow out."""

import re
from collections.abc import Callable

from pydantic import BaseModel, Field

from app.engine.agents import SAFETY, untrusted
from app.engine.definition import NodeSpec, NodeType, WorkflowDefinition, find_problems
from app.engine.llm import LLM, LLMError, LLMReply, LLMRequest, parse_json, schema_prompt

ATTEMPTS = 3

SYSTEM = f"""You plan work for a team of agents. Break the user's request into a small workflow.

Step types:
- research: gathers facts. tools: web_search, read_url, search_knowledge (uploaded documents),
  calculator. Always list the tools it needs; use web_search together with read_url.
- analysis: compares and interprets earlier results. tools: calculator, search_knowledge.
- report: writes the final Markdown report. no tools.
- review: checks the report it depends on and can send it back. no tools.
- approval: pauses until a person approves the previous result. no tools.
- email: drafts one email, and sends it after a person approves it. no tools. Needs email_to.

Rules:
- Steps that do not need each other's results must not depend on each other: they run in parallel.
- Split research by subject, at most five research steps. Never more than 12 steps in total.
- End with a report and a review, unless the request clearly needs neither.
- Add an email step only if the user gave an address, and copy that address exactly.
- ids are short snake_case. Instructions say exactly what that step must deliver.
{SAFETY}"""


class PlannedNode(BaseModel):
    """What the model may decide. Limits, retries and timeouts are not its choice."""

    id: str
    type: NodeType
    name: str
    instructions: str
    depends_on: list[str] = []
    tools: list[str] = []
    email_to: str | None = None


class Plan(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    steps: list[PlannedNode] = Field(min_length=1, max_length=12)


def _to_definition(goal: str, plan: Plan) -> WorkflowDefinition:
    try:
        nodes = [NodeSpec(**step.model_dump()) for step in plan.steps]
    except ValueError as error:
        raise LLMError(f"A step was invalid: {error}") from error
    definition = WorkflowDefinition(goal=goal, nodes=nodes)
    problems = [p.message for p in find_problems(definition)]
    written = {a.rstrip(".").lower() for a in re.findall(r"[^\s,;<>()]+@[^\s,;<>()]+", goal)}
    problems += [
        f"'{n.email_to}' is not an address the user wrote"
        for n in nodes
        if n.email_to and n.email_to.lower() not in written
    ]
    if problems:
        raise LLMError("The plan was invalid: " + "; ".join(problems))
    return definition


def make_plan(
    llm: LLM,
    goal: str,
    documents: list[str],
    memories: list[str],
    on_reply: Callable[[LLMReply], None],
) -> tuple[str, WorkflowDefinition]:
    """Return (name, definition). Invalid plans go back to the model to be corrected."""
    context = f"Request:\n{goal}"
    if documents:
        context += "\n\nUploaded documents:\n" + untrusted("\n".join(documents[:50]))
    if memories:
        context += "\n\nNotes from earlier work:\n" + untrusted("\n".join(memories))
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"{context}\n\n{schema_prompt(Plan)}"},
    ]
    for attempt in range(1, ATTEMPTS + 1):
        reply = llm.complete(
            LLMRequest("plan", messages, json_mode=True,
                       facts={"goal": goal, "documents": documents})
        )  # fmt: skip
        on_reply(reply)  # failed attempts cost tokens too
        try:
            plan = parse_json(reply.text, Plan)
            return plan.name, _to_definition(goal, plan)
        except LLMError as error:
            if attempt == ATTEMPTS:
                raise
            messages += [
                {"role": "assistant", "content": reply.text},
                {"role": "user", "content": f"{error}. Send the whole corrected JSON object."},
            ]
    raise AssertionError("unreachable")
