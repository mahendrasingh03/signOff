# Decisions

The project started from a long written specification. This records where the build follows it,
where it departs, and why. Expect interview questions on exactly these points.

## Corrected

| Specification | Built | Why |
|---|---|---|
| Celery *and* LangGraph both run tasks in parallel | Celery runs one execution; LangGraph runs its steps | Two schedulers for the same steps would disagree after a crash |
| Routes such as `/workflows/{id}` | `/workspaces/{id}/workflows/{id}` | One dependency checks membership for every route, and a test walks the route table to prove it |
| Database query tool for agents | Left out | SQL written by a model cannot be made safe by validation; agents get narrow search tools |
| File manager tool for agents | Left out | No step needs it, and it adds risk |
| Report agent includes source references | Code writes the source list and checks citations | A model can invent a reference; string matching cannot |
| SSE with `EventSource` implied | SSE over `fetch` | `EventSource` cannot send an `Authorization` header, and tokens in URLs leak into logs |
| Agents call tools through MCP | Agents call tools directly; the product *is* an MCP server | A network hop inside one process adds failure modes and no value |
| No mention of memory | Workspace memory with vector recall | It was in the original idea and missing from the specification |

## Simplified

| Left out | Instead | Add it when |
|---|---|---|
| Repository layer | Services use SQLAlchemy directly | The same query is needed in many places |
| S3 storage | Files are `bytea` rows in PostgreSQL, 10 MB at most | Files grow or are served often |
| OpenTelemetry | Every model call, tool call and step is a row, shown in the UI; logs share request and execution ids | More than one service exists |
| OpenAI SDK | A 40-line HTTP client | Provider-specific features are needed |
| React Hook Form, Zod, Recharts, shadcn/ui | Native forms, server validation, one hand-built chart, a small component file | Forms or charts become complex |
| Vector index (HNSW) | Exact search within one workspace | A workspace passes roughly 100,000 passages. A filtered approximate index can silently lose results |

## Known limits

- Email is sent *at most* once, not exactly once. SMTP offers no way to ask whether a message was
  accepted, so a crash during sending is reported to a person instead of being repeated.
- A crash in the middle of a step repeats that step, including its model calls.
- Parallel steps can pass the token check together and overshoot the limit by a few calls.
- The rate limiter lets requests through while Redis is down.
- If the queue is down during sign-up, the confirmation email is lost.
- The PDF uses built-in fonts, which cover Western European text only. Other scripts show as `?`.
