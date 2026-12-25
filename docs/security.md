# Security

| Threat | Defence | Where |
|---|---|---|
| Reading another team's data | Membership check on every workspace route; lookups by id *and* workspace; outsiders get 404 | `api/deps.py`, `test_isolation.py` |
| Prompt injection from pages or documents | Untrusted text is delimited, and more importantly agents have little power: fixed tools, no code or SQL, no side effect without a person | `engine/agents.py`, `tools.py` |
| Data smuggled out in a URL | Agents can only open addresses the user wrote or a search returned | `tools.read_url` |
| Agent emails an attacker | The planner may only use addresses in the user's own request; a person sees the full message | `planner.py`, `graph.py` |
| SSRF | Only public addresses on ports 80 and 443; the connection goes to the address that was checked; every redirect is checked again | `safe_http.py` |
| Stolen refresh token | HttpOnly, SameSite=Strict cookie; rotation; reuse after 10 s ends the whole session | `api/auth.py` |
| Password guessing | Argon2id; limits per address and per account; equal timing for unknown accounts | `security.py` |
| Leaked API key | Stored hashed, revocable, tied to its creator's membership, cannot approve or administer | `api/deps.py` |
| Hostile uploads | Type taken from content, size limits, zip-bomb check | `services/knowledge.py` |
| Script injection in reports | Markdown becomes React elements, never raw HTML; strict CSP | `components/markdown.tsx`, `nginx.conf` |
| Runaway cost | Token and time limits per run, monthly limit per workspace, bounded tool rounds and corrections | `engine/graph.py` |

Prompt injection has no complete fix. A hostile page can still bias what a report says, which is why
sources are listed and a person approves anything that leaves.
