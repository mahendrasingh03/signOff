"""A deterministic stand-in for a language model, so the product runs without an API key.

It is extractive: it plans with simple rules, picks real sentences out of real tool results and
arranges them. It never invents content, and its reports say that they were made in demo mode.
Tests use it too, which keeps CI free of paid calls.
"""

import json
import re
from typing import Any

from app.engine.citations import cited_ids
from app.engine.llm import LLMReply, LLMRequest, ToolRequest, words

NOTE = (
    "*Demo mode: this text was assembled from source sentences by fixed rules, not written by a "
    "language model. Set LLM_PROVIDER=openai for full-quality output.*"
)
_COMMANDS = re.compile(
    r"^(please\s+)?((research|find|summari[sz]e|compare|analy[sz]e|investigate|explain|look up|"
    r"gather facts about|background and key facts about|strengths, weaknesses and criticism of|"
    r"write (a |an )?(short |detailed |professional )?(report|summary|brief)( on| about)?)\s+)+",
    re.IGNORECASE,
)


class DemoLLM:
    def complete(self, request: LLMRequest) -> LLMReply:
        answer = getattr(self, f"_{request.purpose}")(request.facts)
        calls = answer if isinstance(answer, list) else []
        text = "" if calls else answer if isinstance(answer, str) else json.dumps(answer)
        prompt_size = sum(len(str(m.get("content") or "")) for m in request.messages)
        return LLMReply(
            text=text,
            model="demo",
            input_tokens=prompt_size // 4,
            output_tokens=max(1, len(text or json.dumps([c.arguments for c in calls])) // 4),
            tool_calls=calls,
        )

    def _plan(self, facts: dict[str, Any]) -> dict[str, Any]:
        goal = facts["goal"]
        email = re.search(r"[^\s,;<>()]+@[^\s,;<>()]+\.\w+", goal)
        subjects = _subjects(goal)
        about_documents = bool(facts["documents"]) and bool(
            re.search(
                r"\b(document|file|pdf|upload|knowledge base|our|contract|policy)", goal, re.I
            )
        )
        web = ["web_search", "read_url"]
        steps: list[dict[str, Any]] = []
        if about_documents:
            steps.append(_step("documents", "research", "Read uploaded documents",
                               subjects[0], tools=["search_knowledge"]))  # fmt: skip
        if len(subjects) > 1:
            for i, subject in enumerate(subjects[:5], start=1):
                steps.append(_step(f"research_{i}", "research", f"Research {subject}"[:80],
                                   f"Research {subject}", tools=web))  # fmt: skip
        elif not about_documents:
            topic = subjects[0]
            steps.append(
                _step(
                    "background",
                    "research",
                    "Background and key facts",
                    f"Background and key facts about {topic}",
                    tools=web,
                )
            )
            steps.append(
                _step(
                    "critique",
                    "research",
                    "Strengths and weaknesses",
                    f"Strengths, weaknesses and criticism of {topic}",
                    tools=web,
                )
            )
        steps.append(_step("analysis", "analysis", "Analyse and compare",
                           "Compare the findings and identify patterns, strengths and gaps.",
                           [s["id"] for s in steps]))  # fmt: skip
        steps.append(
            _step(
                "report",
                "report",
                "Write the report",
                "Write the final report with an executive summary.",
                ["analysis"],
            )
        )
        steps.append(
            _step(
                "review",
                "review",
                "Check quality and citations",
                "Check completeness and that every citation is real.",
                ["report"],
            )
        )
        if email:
            steps.append(
                _step(
                    "email",
                    "email",
                    "Email the result",
                    "Tell the recipient the report is ready and summarise it.",
                    ["report", "review"],
                    email_to=email.group(0).rstrip("."),
                )
            )
        return {"name": _title(goal)[:120], "steps": steps}

    def _research(self, facts: dict[str, Any]) -> str | list[ToolRequest]:
        used = [h["tool"] for h in facts["history"]]
        query = " ".join(_COMMANDS.sub("", facts["task"]).split()[:12]).strip(" .") or facts["goal"]
        if not used:
            return [
                ToolRequest(f"call_{tool}", tool, json.dumps({"query": query[:300]}))
                for tool in ("web_search", "search_knowledge")
                if tool in facts["tools"]
            ]
        if "read_url" in facts["tools"] and "read_url" not in used:
            hits = [r for h in facts["history"] for r in h["result"].get("results", [])]
            urls = [r["url"] for r in hits if r.get("url")][:2]
            return [
                ToolRequest(f"call_read_{i}", "read_url", json.dumps({"url": url}))
                for i, url in enumerate(urls)
            ] or "Nothing more to read."
        return "Research finished."

    def _research_notes(self, facts: dict[str, Any]) -> dict[str, Any]:
        wanted = set(words(f"{facts['task']} {facts['goal']}"))
        findings = []
        for source in facts["sources"]:
            sentences = _sentences(source["excerpt"])
            ranked = sorted(sentences, key=lambda s: -len(wanted & set(words(s))))[:2]
            findings += [
                {"claim": s, "source_ids": [source["id"]]}
                for s in sentences
                if s in ranked and wanted & set(words(s))
            ]
        topic = _COMMANDS.sub("", facts["task"]).strip(" .")
        count = len(facts["sources"])
        return {
            "summary": f"{count} source{'s' * (count != 1)} collected on {topic}.",
            "findings": findings[:8],
        }

    def _analysis(self, facts: dict[str, Any]) -> str:
        rows, sections, seen = [], [], []
        for item in facts["inputs"]:
            points = _bullets(item["text"])
            rows.append(f"| {item['name']} | {len(points)} | {len(cited_ids(item['text']))} |")
            sections.append(
                f"## {item['name']}\n\n"
                + ("\n".join(list(dict.fromkeys(points))[:4]) or "- No findings.")
            )
            seen.append({w for p in points for w in words(p) if len(w) > 4 and w.isalpha()})
        shared = sorted(set.intersection(*seen))[:8] if len(seen) > 1 else []
        overlap = f"\n\nTerms every part mentions: {', '.join(shared)}." if shared else ""
        table = "| Part | Findings | Sources cited |\n|---|---|---|\n" + "\n".join(rows)
        return "## Coverage\n\n" + table + overlap + "\n\n" + "\n\n".join(sections)

    def _report(self, facts: dict[str, Any]) -> str:
        text = "\n\n".join(item["text"] for item in facts["inputs"])
        # The first finding of each section, so every subject appears in the summary.
        sections = [_bullets(s) for s in text.split("\n## ")]
        top = [bullets[0] for bullets in sections if bullets][:5]
        summary = "\n".join(top) or "- The research steps found no usable sources."
        return (
            f"# {_title(facts['goal'])}\n\n{NOTE}\n\n## Executive summary\n\n"
            f"The strongest findings for the request “{facts['goal'].strip()}” are:\n\n{summary}"
            f"\n\n{text}\n\n## Limitations\n\nThis report covers only the sources listed below. "
            "Check time-sensitive facts such as prices before relying on them."
        )

    def _review(self, facts: dict[str, Any]) -> dict[str, Any]:
        # Citations and length are checked in code for every provider. This adds no judgement.
        return {"approved": True, "issues": []}

    def _email(self, facts: dict[str, Any]) -> dict[str, Any]:
        points = [re.sub(r"\s*\[S[^\]]*\]", "", b) for b in _bullets(facts["inputs"][0]["text"])]
        return {
            "subject": f"Report ready: {_title(facts['goal'])}"[:200],
            "body": "Hello,\n\nThe report you were expecting is ready. The main points are:\n\n"
            + "\n".join(list(dict.fromkeys(points))[:4])
            + "\n\nRegards,\nSignoff (demo mode)",
        }


def _step(
    id: str, type: str, name: str, instructions: str,
    depends_on: list[str] | None = None, **extra: Any,
) -> dict[str, Any]:  # fmt: skip
    return {"id": id, "type": type, "name": name, "instructions": instructions,
            "depends_on": depends_on or [], **extra}  # fmt: skip


def _topic(goal: str) -> str:
    first = re.split(r"[.;\n]| and (?:email|send|write|generate|create|produce)\b|, (?:compare|"
                     r"analy[sz]e|and|then)\b", goal.strip(), maxsplit=1)[0]  # fmt: skip
    return _COMMANDS.sub("", first).strip(" .,") or goal.strip()


def _subjects(goal: str) -> list[str]:
    """'Compare A, B and C' becomes three subjects; anything else stays one."""
    match = re.match(r"\s*(?:please\s+)?compare\s+(.+?)(?:\s+(?:for|in terms|with respect|by|on)\b"
                     r"|[.;\n]| and (?:email|send|write|generate|create|produce)\b|$)",
                     goal, re.IGNORECASE)  # fmt: skip
    if match:
        parts = re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+|\s+vs\.?\s+|\s+with\s+", match.group(1))
        parts = [p.strip() for p in parts if p.strip()]
        if len(parts) > 1:
            return parts
    return [_topic(goal)]


def _title(goal: str) -> str:
    subjects = _subjects(goal)
    title = " vs ".join(subjects) if len(subjects) > 1 else subjects[0]
    return title[:1].upper() + title[1:100]


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [s for p in parts if 40 <= len(s := re.sub(r"\s+", " ", p).strip()) <= 400]


def _bullets(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("- ")]
