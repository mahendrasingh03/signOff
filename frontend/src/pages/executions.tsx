import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { Async, Badge, Empty, PageHeader, Pager, Panel, Select } from "../components/ui";
import { api } from "../lib/api";
import { dateTime, duration } from "../lib/format";
import type { ExecutionRow, Page } from "../lib/types";
import { useWorkspace } from "../lib/workspace";

const FILTERS: Record<string, string> = {
  "All executions": "",
  "In progress": "&status=QUEUED&status=RUNNING&status=PAUSED&status=WAITING_FOR_APPROVAL",
  Completed: "&status=COMPLETED",
  Failed: "&status=FAILED",
  Cancelled: "&status=CANCELLED",
};

export function ExecutionsPage() {
  const { base, home } = useWorkspace();
  const [offset, setOffset] = useState(0);
  const [filter, setFilter] = useState("All executions");
  const list = useQuery({
    queryKey: [base, "executions", filter, offset],
    queryFn: () => api.get<Page<ExecutionRow>>(`${base}/executions?offset=${offset}${FILTERS[filter]}`),
    refetchInterval: 5_000,
  });
  return (
    <>
      <PageHeader title="Executions" actions={
        <Select label="Show" value={filter} onChange={(e) => { setFilter(e.target.value); setOffset(0); }}>
          {Object.keys(FILTERS).map((f) => <option key={f}>{f}</option>)}
        </Select>} />
      <Panel flush>
        <Async query={list}>{(page) => page.items.length === 0
          ? <Empty title="No executions here">Run a workflow and it will appear in this list.</Empty>
          : <>
              <div className="overflow-x-auto">
                <table className="w-full min-w-2xl text-left text-sm">
                  <thead className="text-muted"><tr>{["Workflow", "Status", "Started", "Working time"].map((h) => <th key={h} className="border-b border-line px-5 py-3 font-semibold">{h}</th>)}</tr></thead>
                  <tbody>{page.items.map((e) => (
                    <tr key={e.id} className="border-b border-line last:border-0">
                      <td className="px-5 py-3"><Link to={`${home}/executions/${e.id}`} className="font-semibold hover:text-route hover:underline">{e.workflow_name}</Link>
                        {e.error && <p className="max-w-md truncate text-fail">{e.error}</p>}</td>
                      <td className="px-5 py-3"><Badge status={e.status} /></td>
                      <td className="px-5 py-3 whitespace-nowrap">{dateTime(e.created_at)}</td>
                      <td className="px-5 py-3 whitespace-nowrap">{e.active_seconds ? duration(e.active_seconds) : "–"}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
              <Pager {...page} onChange={setOffset} />
            </>}
        </Async>
      </Panel>
    </>
  );
}
