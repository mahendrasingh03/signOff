from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import text

from app.api.deps import Db, Viewer

router = APIRouter(prefix="/workspaces/{workspace_id}/analytics", tags=["analytics"])


def _all(db: Any, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in db.execute(text(sql), params).mappings().all()]


@router.get("/overview")
def overview(access: Viewer, db: Db) -> dict[str, Any]:
    ws = access.workspace_id
    counts = _all(db, """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE status = 'COMPLETED') AS completed,
               count(*) FILTER (WHERE status = 'FAILED') AS failed,
               count(*) FILTER (WHERE status IN ('QUEUED', 'RUNNING', 'PAUSED',
                                                 'WAITING_FOR_APPROVAL')) AS active,
               avg(active_seconds) FILTER (WHERE status = 'COMPLETED') AS average_seconds
        FROM executions WHERE workspace_id = :ws""", ws=ws)[0]  # fmt: skip
    usage = _all(db, """
        SELECT coalesce(sum(input_tokens + output_tokens), 0) AS tokens,
               coalesce(sum(cost_usd), 0) AS cost_usd,
               count(*) FILTER (WHERE cost_usd IS NULL) AS unpriced_calls
        FROM usage_records WHERE workspace_id = :ws""", ws=ws)[0]  # fmt: skip
    others = _all(db, """
        SELECT (SELECT count(*) FROM workflows WHERE workspace_id = :ws) AS workflows,
               (SELECT count(*) FROM approvals
                WHERE workspace_id = :ws AND status = 'PENDING') AS pending_approvals""",
        ws=ws)[0]  # fmt: skip
    activity = _all(db, """
        SELECT a.action, a.target, u.name AS "user", a.created_at
        FROM audit_logs a LEFT JOIN users u ON u.id = a.user_id
        WHERE a.workspace_id = :ws ORDER BY a.created_at DESC LIMIT 8""", ws=ws)  # fmt: skip
    return {"executions": counts, "usage": usage, **others, "recent_activity": activity}


@router.get("/usage")
def usage(access: Viewer, db: Db, days: Annotated[int, Query(ge=1, le=90)] = 14) -> dict[str, Any]:
    daily = _all(db, """
        SELECT to_char(day, 'YYYY-MM-DD') AS day,
               coalesce(sum(u.input_tokens), 0) AS input_tokens,
               coalesce(sum(u.output_tokens), 0) AS output_tokens,
               coalesce(sum(u.cost_usd), 0) AS cost_usd
        FROM generate_series(date_trunc('day', now() AT TIME ZONE 'UTC')
                                 - make_interval(days => :days - 1),
                             date_trunc('day', now() AT TIME ZONE 'UTC'),
                             interval '1 day') AS day
        LEFT JOIN usage_records u ON u.workspace_id = :ws
             AND u.created_at AT TIME ZONE 'UTC' >= day
             AND u.created_at AT TIME ZONE 'UTC' < day + interval '1 day'
        GROUP BY day ORDER BY day""", ws=access.workspace_id, days=days)  # fmt: skip
    models = _all(db, """
        SELECT model, count(*) AS calls, sum(input_tokens) AS input_tokens,
               sum(output_tokens) AS output_tokens, sum(cost_usd) AS cost_usd
        FROM usage_records WHERE workspace_id = :ws
        GROUP BY model ORDER BY sum(input_tokens + output_tokens) DESC""",
        ws=access.workspace_id)  # fmt: skip
    return {"daily": daily, "models": models}


@router.get("/agent-performance")
def agent_performance(access: Viewer, db: Db) -> list[dict[str, Any]]:
    return _all(db, """
        WITH tokens AS (
            SELECT agent, sum(input_tokens + output_tokens) AS tokens
            FROM usage_records WHERE workspace_id = :ws GROUP BY agent
        )
        SELECT t.type AS agent, count(*) AS runs,
               count(*) FILTER (WHERE t.status = 'COMPLETED') AS completed,
               count(*) FILTER (WHERE t.status = 'FAILED') AS failed,
               sum(greatest(t.attempts - 1, 0)) AS retries,
               count(*) FILTER (WHERE t.revision > 0) AS corrections,
               avg(extract(epoch FROM t.finished_at - t.started_at))
                   FILTER (WHERE t.status = 'COMPLETED' AND t.type <> 'email') AS average_seconds,
               coalesce(max(k.tokens), 0) AS tokens
        FROM execution_tasks t
        JOIN executions e ON e.id = t.execution_id
        LEFT JOIN tokens k ON k.agent = t.type
        WHERE e.workspace_id = :ws AND t.status <> 'SKIPPED' AND t.type <> 'approval'
        GROUP BY t.type ORDER BY t.type""", ws=access.workspace_id)  # fmt: skip
