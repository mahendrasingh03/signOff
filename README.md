# Signoff

Describe a task in plain language. Signoff plans it as a workflow, runs specialised AI agents
on it in parallel, checks their citations, and stops for a person before anything leaves the
workspace.

![An execution waiting for approval](docs/screenshot.png)

*Sample run in demo mode with sample web pages.*

## Run it

You need Docker. No API key is required.

```bash
docker compose up --build
```

| Address | What it is |
|---|---|
| http://localhost:3000 | The app. Create an account, then a workspace. |
| http://localhost:3000/api/docs | OpenAPI documentation |
| http://localhost:8025 | Mailpit, which catches every email the app sends |

Try: *Compare Shopify, WooCommerce and Magento and email the summary to sam@example.com*. Approve
the email, then look in Mailpit.

### Connect a language model

Without a key the app runs in **demo mode**: Wikipedia research is real, but agents arrange source
sentences by fixed rules. For real planning, analysis and writing, copy `.env.example` to `.env`,
fill in the lines below and run `docker compose up -d` again. Any endpoint that speaks the OpenAI
chat completions protocol works, including hosted free tiers and local models.

```bash
LLM_PROVIDER=openai
LLM_API_KEY=...
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
```

## What it does

- **Plans** a validated workflow from plain language, which you edit in a visual editor.
- **Runs** independent steps in parallel, with retries, time and token limits, and live progress.
- **Survives failures**: a crashed worker's execution continues from its last checkpoint.
- **Checks quality**: a reviewer agent sends work back, and code verifies every citation.
- **Asks a person** before sending email. The approved text is exactly what is sent.
- **Uses your documents** (PDF, DOCX, TXT) and remembers conclusions from earlier runs.
- **Isolates teams** with workspaces, four roles, invitations, API keys and an audit log.
- **Shows cost**: tokens and estimated price per step, agent, model and day.
- **Speaks MCP**, so clients such as Claude Desktop can start workflows and read reports.

## Stack

Python, FastAPI, LangGraph, Celery, PostgreSQL with pgvector, Redis, SQLAlchemy 2, Alembic, MCP.
React, TypeScript, Vite, Tailwind CSS, TanStack Query, React Flow. Docker, GitHub Actions,
Prometheus, Grafana.

## Tests

```bash
make test                                   # backend, in containers
cd frontend && npm install && npx playwright install chromium
npm run test:e2e                            # browser tests, with the stack running
```

Backend tests use real PostgreSQL and Redis and replace only the model, the web and SMTP. They
cover crash recovery, worker races, parallelism, approval, tenant isolation, SSRF and more.

## Develop

Run `docker compose up`, then `cd frontend && npm run dev -- --port 5173` for hot reload. The dev
server forwards `/api` to `localhost:8000`, so also publish that port in a
`docker-compose.override.yml`, or start the API yourself with `uvicorn app.main:app --reload`.

Dashboards: `docker compose --profile monitoring up -d`, then http://localhost:3001 (admin/admin).

MCP server for a client that runs commands (create the key under Settings):

```bash
docker compose run --rm -T -e SIGNOFF_API_KEY=so_... api python -m app.mcp_server
```

## Deploy

1. In `.env`: `ENVIRONMENT=production`, an `https://` `APP_URL`, `JWT_SECRET` from
   `openssl rand -hex 32`, a strong `POSTGRES_PASSWORD`, and real SMTP settings.
2. Put a TLS proxy (Caddy, a cloud load balancer) in front of port 3000. It becomes the client
   address the API sees, so set `set_real_ip_from` in `frontend/nginx.conf` for correct per-IP limits.
3. Commit `frontend/package-lock.json` and run `make lock`, so builds are repeatable.
4. Back up the PostgreSQL volume. It holds everything except the queue, which rebuilds itself.

Scale `worker` freely. Keep one `scheduler`.

## More

- [Architecture](docs/architecture.md): modules, execution engine, data model
- [Decisions](docs/decisions.md): what was chosen, what was left out, and why
- [Security](docs/security.md): threats and defences
