import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { Async, Button, Empty, PageHeader, Pager, Panel, TextArea, useFeedback } from "../components/ui";
import { api } from "../lib/api";
import { ago } from "../lib/format";
import type { Definition, ExecutionRow, Page, Workflow, WorkflowRow } from "../lib/types";
import { useWorkspace } from "../lib/workspace";

const EXAMPLES = [
  "Compare Shopify, WooCommerce and Magento",
  "Research electric vehicle batteries and write a report",
  "Summarise our uploaded documents",
];

/** Plans a workflow from plain language and opens it in the editor, where a person checks it. */
export function GoalForm() {
  const { base, home } = useWorkspace();
  const [goal, setGoal] = useState("");
  const navigate = useNavigate();
  const queries = useQueryClient();
  const plan = useMutation({
    mutationFn: async () => {
      const made = await api.post<{ name: string; definition: Definition }>(`${base}/workflows/generate`, { goal });
      return api.post<Workflow>(`${base}/workflows`, { name: made.name, description: goal.slice(0, 500), definition: made.definition });
    },
    onSuccess: (workflow) => {
      void queries.invalidateQueries({ queryKey: [base] });
      navigate(`${home}/workflows/${workflow.id}`);
    },
  });
  return (
    <Panel>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); plan.mutate(); }}>
        <TextArea label="Describe the task" value={goal} onChange={(e) => setGoal(e.target.value)} rows={3} minLength={3} maxLength={4000} required
          placeholder="Compare the pricing and features of three project management tools, and email the report to sam@example.com" />
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <Button type="submit" kind="primary" busy={plan.isPending}>{plan.isPending ? "Planning…" : "Plan this task"}</Button>
          <span className="text-sm text-muted">You check the plan before anything runs.</span>
        </div>
        {plan.error && <p role="alert" className="text-sm font-medium text-fail">{plan.error.message}</p>}
        {!goal && (
          <ul className="flex flex-wrap gap-2 pt-1">{EXAMPLES.map((x) => (
            <li key={x}><button type="button" onClick={() => setGoal(x)} className="rounded-md bg-paper px-3 py-1.5 text-left text-sm hover:bg-route-soft">{x}</button></li>
          ))}</ul>
        )}
      </form>
    </Panel>
  );
}

const BLANK: Definition = {
  goal: "Describe what this workflow should achieve",
  nodes: [{
    id: "research_1", type: "research", name: "Research", instructions: "", depends_on: [], when: "approved",
    tools: ["web_search", "read_url"], max_retries: 2, timeout_seconds: 180, email_to: null, position: null,
  }],
  limits: { max_tokens: 200_000, timeout_seconds: 1200, max_revisions: 1 },
};

export function NewWorkflowPage() {
  const { base, home } = useWorkspace();
  const navigate = useNavigate();
  const { toast } = useFeedback();
  const blank = useMutation({
    mutationFn: () => api.post<Workflow>(`${base}/workflows`, { name: "Untitled workflow", definition: BLANK }),
    onSuccess: (w) => navigate(`${home}/workflows/${w.id}`),
    onError: (e: Error) => toast(e.message, "fail"),
  });
  return (
    <>
      <PageHeader title="New workflow" actions={<Button busy={blank.isPending} onClick={() => blank.mutate()}>Start from a blank one</Button>}>
        Describe the outcome you want. The orchestrator splits it into steps and picks an agent for each.
      </PageHeader>
      <GoalForm />
    </>
  );
}

export function useRunWorkflow() {
  const { base, home } = useWorkspace();
  const navigate = useNavigate();
  const queries = useQueryClient();
  const { toast } = useFeedback();
  return useMutation({
    // One key per click: a repeated request returns the same execution, not a second one.
    mutationFn: (id: string) =>
      api.post<ExecutionRow>(`${base}/workflows/${id}/execute`, undefined, { "Idempotency-Key": crypto.randomUUID() }),
    onSuccess: (execution) => {
      void queries.invalidateQueries({ queryKey: [base] });
      navigate(`${home}/executions/${execution.id}`);
    },
    onError: (e: Error) => toast(e.message, "fail"),
  });
}

export function WorkflowsPage() {
  const { base, home, can } = useWorkspace();
  const [offset, setOffset] = useState(0);
  const navigate = useNavigate();
  const queries = useQueryClient();
  const { toast, confirm } = useFeedback();
  const run = useRunWorkflow();
  const list = useQuery({ queryKey: [base, "workflows", offset], queryFn: () => api.get<Page<WorkflowRow>>(`${base}/workflows?offset=${offset}`) });
  const change = useMutation({
    mutationFn: async ({ id, action }: { id: string; action: "delete" | "duplicate" }) => {
      if (action === "delete") await api.delete(`${base}/workflows/${id}`);
      else await api.post(`${base}/workflows/${id}/duplicate`);
    },
    onSuccess: (_, { action }) => {
      void queries.invalidateQueries({ queryKey: [base] });
      toast(action === "delete" ? "Workflow deleted" : "Workflow duplicated");
    },
    onError: (e: Error) => toast(e.message, "fail"),
  });
  const remove = async (w: WorkflowRow) => {
    const sure = await confirm({ title: `Delete “${w.name}”?`, body: "All its versions are deleted. Past executions and their reports stay.", action: "Delete workflow" });
    if (sure) change.mutate({ id: w.id, action: "delete" });
  };
  return (
    <>
      <PageHeader title="Workflows" actions={can("MEMBER") && <Button kind="primary" onClick={() => navigate(`${home}/workflows/new`)}>New workflow</Button>} />
      <Panel flush>
        <Async query={list}>{(page) => page.items.length === 0
          ? <Empty title="No workflows yet" action={can("MEMBER") && <Link className="font-semibold text-route underline" to={`${home}/workflows/new`}>Create a workflow</Link>}>
              A workflow is a plan of steps that agents carry out for you, as often as you like.</Empty>
          : <>
              <ul>{page.items.map((w) => (
                <li key={w.id} className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3.5 last:border-0">
                  <div className="min-w-0 grow basis-64">
                    <Link to={`${home}/workflows/${w.id}`} className="font-semibold hover:text-route hover:underline">{w.name}</Link>
                    <p className="truncate text-sm text-muted">{w.description || "No description"}</p>
                    <p className="text-sm text-muted">Version {w.version}, edited {ago(w.updated_at)}</p>
                  </div>
                  {can("MEMBER") && (
                    <div className="flex flex-wrap gap-2">
                      <Button kind="primary" busy={run.isPending && run.variables === w.id} onClick={() => run.mutate(w.id)}>Run</Button>
                      <Button onClick={() => change.mutate({ id: w.id, action: "duplicate" })}>Duplicate</Button>
                      <Button kind="danger" onClick={() => void remove(w)}>Delete</Button>
                    </div>
                  )}
                </li>
              ))}</ul>
              <Pager {...page} onChange={setOffset} />
            </>}
        </Async>
      </Panel>
    </>
  );
}
