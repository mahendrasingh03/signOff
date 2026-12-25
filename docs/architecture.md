# Architecture

A modular monolith: one Python codebase, started as three processes (API, worker, scheduler).

```mermaid
flowchart LR
  Browser -->|HTTPS| Web[nginx + React]
  MCP[MCP client] --> McpServer[MCP server]
  Web -->|/api| API[FastAPI]
  API --> PG[(PostgreSQL + pgvector)]
  McpServer --> PG
  API -->|enqueue| Redis[(Redis)]
  Redis --> Worker[Celery worker + LangGraph]
  Scheduler[Celery beat] -->|sweep| Redis
  Worker --> PG
  Worker --> LLM[Model API]
  Worker --> Net[Web search and pages]
  Worker --> SMTP
```

| Path in `backend/app` | Responsibility |
|---|---|
| `api/` | HTTP: input validation, authorisation, response shape |
| `services/` | Workflows, execution lifecycle, knowledge, usage, mail, PDF |
| `engine/definition.py` | The workflow format and its validation |
| `engine/planner.py` | Natural language to validated workflow |
| `engine/graph.py` | Scheduling, parallelism, corrections, approvals (LangGraph) |
| `engine/runner.py` | Claiming, leases, checkpoints, final result |
| `engine/agents.py`, `tools.py` | The agents and what they may touch |
| `worker.py` | Celery tasks |

## One execution

```mermaid
sequenceDiagram
  participant U as User
  participant A as API
  participant D as PostgreSQL
  participant W as Worker
  U->>A: POST execute (Idempotency-Key)
  A->>D: insert execution QUEUED with snapshots
  A-)W: message through Redis
  W->>D: claim with a lease, RUNNING
  loop each round
    W->>W: schedule: redo, skip or start steps
    W->>W: run ready steps in parallel
    W->>D: results, events, checkpoint
  end
  W->>D: approval needed, WAITING, lease released
  U->>A: approve
  A->>D: decision saved, QUEUED
  A-)W: message
  W->>D: load checkpoint and continue
  A--)U: every event over SSE
```

**The graph is fixed; the workflow is data.** `schedule` reads the definition and results, and
returns the steps that can start. LangGraph runs them with `Send` and checkpoints the round.
Corrections are easy this way: a rejected review clears its target and everything built on it, and
the next round runs them again. Each step's revision number bounds the loop.

One cost: a round ends when its slowest step ends, so a step whose own inputs are ready can wait
for an unrelated one.

**Who may run it.** Celery can deliver a message twice, and workers can die. A worker therefore
claims the row with a conditional `UPDATE`, renews a 60-second lease from a heartbeat thread, and
must still own the lease to write the result. A message is only a hint; the database decides.

**After a crash** the lease expires, the sweeper (every 30 s) queues the execution again, and the
next worker continues from the last checkpoint. Steps that finished after that checkpoint are read
back from `execution_tasks`, not paid for twice. After three crashes the execution fails.

**Statuses.** `QUEUED → RUNNING → COMPLETED | FAILED | CANCELLED`, with `WAITING_FOR_APPROVAL` and
`PAUSED` returning to `QUEUED`. `FAILED → QUEUED` by retry. Waiting time does not count towards the
time limit, and no worker is held while waiting.

**Live updates.** Events are rows in `execution_logs`, and the SSE endpoint polls the table. Any
API process can serve any execution, and `Last-Event-ID` resumes without gaps. Writers take a
per-execution advisory lock so that ids become visible in order.

## Data model

Core tables; `refresh_tokens`, `email_tokens`, `invitations`, `api_keys`, `audit_logs`, `files` and
`outbound_emails` complete the set.

```mermaid
erDiagram
  users ||--o{ workspace_members : has
  workspaces ||--o{ workspace_members : has
  workspaces ||--o{ agents : configures
  workspaces ||--o{ workflows : owns
  workflows ||--o{ workflow_versions : "saved as"
  workspaces ||--o{ executions : owns
  workflows |o--o{ executions : "started as"
  executions ||--o{ execution_tasks : has
  executions ||--o{ agent_tool_calls : has
  executions ||--o{ execution_logs : has
  executions ||--o{ approvals : asks
  executions |o--o{ usage_records : spends
  workspaces ||--o{ documents : owns
  documents ||--o{ document_chunks : "split into"
  workspaces ||--o{ memories : remembers
```

Every table a user can reach through an id carries `workspace_id`, and every lookup filters on both.
