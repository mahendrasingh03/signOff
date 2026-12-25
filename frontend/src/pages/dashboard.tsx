import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { Async, Badge, Empty, PageHeader, Panel } from "../components/ui";
import { api } from "../lib/api";
import { ago, compact, duration, money, plural } from "../lib/format";
import type { ExecutionRow, Page } from "../lib/types";
import { useWorkspace } from "../lib/workspace";
import { GoalForm } from "./workflows";

interface Overview {
  executions: { total: number; completed: number; failed: number; active: number; average_seconds: number | null };
  usage: { tokens: number; cost_usd: string; unpriced_calls: number };
  workflows: number;
  pending_approvals: number;
  recent_activity: { action: string; target: string; user: string | null; created_at: string }[];
}

const ACTIONS: Record<string, string> = {
  "workspace.created": "created the workspace", "workspace.updated": "changed the settings of",
  "workflow.created": "created", "workflow.updated": "edited", "workflow.deleted": "deleted",
  "execution.started": "ran", "document.uploaded": "uploaded", "document.deleted": "deleted",
  "member.invited": "invited", "member.joined": "joined as", "member.removed": "removed member",
  "member.role_changed": "changed the role of", "invitation.revoked": "withdrew the invitation for",
  "approval.approved": "approved", "approval.rejected": "rejected", "agent.updated": "configured the",
  "api_key.created": "created the API key", "api_key.revoked": "revoked the API key",
};
export const describe = (action: string) => ACTIONS[action] ?? action;

export function DashboardPage() {
  const { base, home, can } = useWorkspace();
  const overview = useQuery({ queryKey: [base, "overview"], queryFn: () => api.get<Overview>(`${base}/analytics/overview`), refetchInterval: 10_000 });
  const recent = useQuery({ queryKey: [base, "executions", "recent"], queryFn: () => api.get<Page<ExecutionRow>>(`${base}/executions?limit=6`), refetchInterval: 10_000 });
  return (
    <>
      <PageHeader title="What needs doing?" />
      {can("MEMBER") && <GoalForm />}
      <Async query={overview}>{(o) => (
        <>
          {o.pending_approvals > 0 && (
            <Link to={`${home}/approvals`} className="mt-6 block rounded-md bg-hold px-5 py-3.5 font-bold text-ink hover:brightness-105">
              {plural(o.pending_approvals, "decision")} waiting for you
            </Link>
          )}
          <dl className="mt-6 grid grid-cols-2 gap-px overflow-hidden rounded-md border border-line bg-line sm:grid-cols-4">
            {[
              ["Workflows", o.workflows], ["Active now", o.executions.active], ["Completed", o.executions.completed], ["Failed", o.executions.failed],
              ["Average run", duration(o.executions.average_seconds)], ["Tokens used", compact(o.usage.tokens)],
              ["Estimated cost", money(o.usage.cost_usd)], ["Calls without a price", o.usage.unpriced_calls],
            ].map(([label, value]) => (
              <div key={label} className="flex flex-col-reverse justify-end bg-panel px-5 py-3.5">
                <dt className="text-sm text-muted">{label}</dt><dd className="text-xl font-bold">{value}</dd>
              </div>
            ))}
          </dl>
          <div className="mt-6 grid gap-6 lg:grid-cols-[3fr_2fr]">
            <Panel title="Recent executions" flush>
              <Async query={recent}>{(page) => page.items.length === 0
                ? <Empty title="Nothing has run yet">Describe a task above, check the plan, and run it.</Empty>
                : <ul>{page.items.map((e) => (
                    <li key={e.id} className="border-b border-line last:border-0">
                      <Link to={`${home}/executions/${e.id}`} className="flex items-center justify-between gap-4 px-5 py-3 hover:bg-route-soft">
                        <span className="min-w-0"><span className="block truncate font-semibold">{e.workflow_name}</span>
                          <span className="text-sm text-muted">{ago(e.created_at)}</span></span>
                        <Badge status={e.status} />
                      </Link>
                    </li>
                  ))}</ul>}
              </Async>
            </Panel>
            <Panel title="Activity" flush>
              <ul className="px-5 py-2 text-sm">{o.recent_activity.map((a, i) => (
                <li key={i} className="py-2">
                  <span className="font-semibold">{a.user ?? "Someone"}</span> {describe(a.action)} <span className="wrap-anywhere">{a.target}</span>
                  <span className="block text-muted">{ago(a.created_at)}</span>
                </li>
              ))}</ul>
            </Panel>
          </div>
        </>
      )}</Async>
    </>
  );
}
