"""Citation handling in plain code. A model can invent a reference; this cannot."""

import re
from typing import Any

_GROUP = re.compile(r"\[(S\d+\.\d+(?:\s*[,;]\s*S\d+\.\d+)*)\]")
_ID = re.compile(r"S\d+\.\d+")


def cited_ids(text: str) -> list[str]:
    """Source ids in order of first use."""
    return list(dict.fromkeys(i for group in _GROUP.findall(text) for i in _ID.findall(group)))


def check_report(text: str, sources: list[dict[str, Any]]) -> list[str]:
    """Problems that need no judgement, so they need no model."""
    known, used = {s["id"] for s in sources}, cited_ids(text)
    issues = []
    if len(text.split()) < 40:
        issues.append("The report is too short to be useful.")
    if unknown := [i for i in used if i not in known]:
        issues.append(f"These citations match no collected source: {', '.join(unknown)}.")
    if known and not any(i in known for i in used):
        issues.append("The report cites none of the collected sources.")
    return issues


def number_citations(text: str, sources: list[dict[str, Any]]) -> str:
    """Turn [S1.2] into [1] and append a source list built from what was really collected."""
    by_id = {s["id"]: s for s in sources}
    numbers: dict[tuple[str, str | None], int] = {}
    listed: list[dict[str, Any]] = []

    def replace(match: re.Match[str]) -> str:
        found = set()
        for source_id in _ID.findall(match.group(1)):
            if source := by_id.get(source_id):
                key = (source["title"], source["url"])
                if key not in numbers:
                    listed.append(source)
                    numbers[key] = len(listed)
                found.add(numbers[key])
        return "".join(f"[{n}]" for n in sorted(found)) or "[citation removed: unknown source]"

    body = _GROUP.sub(replace, text).rstrip()
    if not listed:
        return body
    lines = [
        f"{n}. {s['title']}" + (f" — <{s['url']}>" if s["url"] else " (uploaded document)")
        for n, s in enumerate(listed, start=1)
    ]
    return body + "\n\n## Sources\n\n" + "\n".join(lines)
