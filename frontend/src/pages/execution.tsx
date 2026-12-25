import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { ApprovalCard } from "../components/approval";
import { Markdown } from "../components/markdown";
import { Timeline } from "../components/timeline";
import { Async, Badge, Button, Notice, PageHeader, Panel, useFeedback } from "../components/ui";
import { api, download } from "../lib/api";
import { clock, duration, money, number, plural } from "../lib/format";
import { useExecutionStream } from "../lib/stream";
import { FINISHED, TOOL_NAMES, type Execution } from "../lib/types";
import { useWorkspace } from "../lib/workspace";

export function ExecutionPage() {
  const { executionId } = useParams();
  const { base, home, can } = useWorkspace();
  const queries = useQueryClient();
  const path = `${base}/executions/${executionId}`;
  const key = [base, "execution", executionId];
  const execution = useQuery({ queryKey: key, queryFn: () => api.get<Execution>(path) });
  const active = !!execution.data && !FINISHED.includes(execution.data.status);

  // Events arrive in bursts. Reload the details at most a few times a second.
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const refresh = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void queries.invalidateQueries({ queryKey: [base, "execution", executionId] }), 250);
  }, [queries, base, executionId]);
  const connected = useExecutionStream(`${path}/stream`, active, refresh);

  return (
    <Async query={execution}>{(e) => (
      <>
        <PageHeader title={e.workflow_name} actions={can("MEMBER") && <ControlButtons execution={e} path={path} onChanged={refresh} />}>
          <p className="text-ink">{e.goal}</p>
          <p className="mt-2 flex flex-wrap items-center gap-3">
            <Badge status={e.status} />
            {e.control === "pause" && <span>Pausing after the current steps</span>}
            {e.control === "cancel" && <span>Cancelling</span>}
            {active && <span>{connected ? "Updating live" : "Connecting to live updates"}</span>}
            {e.workflow_id && <Link className="text-route underline" to={`${home}/workflows/${e.workflow_id}`}>Open the workflow</Link>}
          </p>
        </PageHeader>
        <Details execution={e} path={path} onChanged={refresh} />
      </>
    )}</Async>
  );
}

function ControlButtons({ execution: e, path, onChanged }: { execution: Execution; path: string; onChanged: () => void }) {
  const { toast, confirm } = useFeedback();
  const act = useMutation({
    mutationFn: (action: string) => api.post(`${path}/${action}`),
    onSuccess: onChanged,
    onError: (error: Error) => toast(error.message, "fail"),
  });
  const cancel = async () => {
    if (await confirm({ title: "Cancel this execution?", body: "It stops for good. Finished steps stay visible.", action: "Cancel execution" })) act.mutate("cancel");
  };
  if (e.status === "FAILED") return <Button kind="primary" busy={act.isPending} onClick={() => act.mutate("retry")}>Retry from the failed step</Button>;
  if (FINISHED.includes(e.status)) return null;
  return (
    <>
      {e.status === "PAUSED" || e.control === "pause"
        ? <Button kind="primary" busy={act.isPending} onClick={() => act.mutate("resume")}>Resume</Button>
        : <Button busy={act.isPending} onClick={() => act.mutate("pause")}>Pause</Button>}
      <Button kind="danger" disabled={act.isPending} onClick={() => void cancel()}>Cancel</Button>
    </>
  );
}

function Details({ execution: e, path, onChanged }: { execution: Execution; path: string; onChanged: () => void }) {
  const [selected, setSelected] = useState<string | null>(null);
  const { toast } = useFeedback();
  const task = e.tasks.find((t) => `${t.node_id}:${t.revision}` === selected);
  const calls = task ? e.tool_calls.filter((c) => c.node_id === task.node_id) : [];
  const sum = (pick: (u: Execution["usage"][number]) => number) => e.usage.reduce((total, u) => total + pick(u), 0);
  const unpriced = sum((u) => u.unpriced_calls);
  return (
    <div className="space-y-6">
      {e.error && <Notice tone={e.status === "FAILED" ? "fail" : "neutral"}>{e.error}</Notice>}
      {e.approvals.filter((a) => a.status === "PENDING").map((a) => <ApprovalCard key={a.id} approval={a} onDecided={onChanged} />)}
      {e.review_outcome === "rejected" && (
        <Notice tone="hold"><strong>The reviewer did not approve this report.</strong> It used all its corrections. Select the review step to see what is missing.</Notice>
      )}

      <Panel title="Timeline" flush actions={
        <span className="text-sm text-muted">
          {e.active_seconds > 0 && `${duration(e.active_seconds)} of work, `}{number(sum((u) => u.input_tokens + u.output_tokens))} tokens, {money(sum((u) => Number(u.cost_usd ?? 0)))}
          {unpriced > 0 && ` plus ${plural(unpriced, "call")} without a price`}
        </span>}>
        <Timeline execution={e} selected={selected} onSelect={(k) => setSelected(k === selected ? null : k)} />
        {!task && e.tasks.length > 0 && <p className="px-5 py-2.5 text-sm text-muted">Select a step to see its tools and result.</p>}
      </Panel>

      {task && (
        <Panel title={task.name} actions={<Button kind="quiet" onClick={() => setSelected(null)}>Close</Button>}>
          <div className="space-y-5">
            {task.error && <Notice tone={task.status === "FAILED" ? "fail" : "hold"}>{task.error}</Notice>}
            {calls.length > 0 && (
              <div>
                <h3 className="mb-1 font-bold">Tools used</h3>
                {calls.map((c) => (
                  <details key={c.id} className="border-b border-line py-2 text-sm last:border-0">
                    <summary><strong>{TOOL_NAMES[c.tool] ?? c.tool}</strong> <span className="wrap-anywhere">{Object.values(c.arguments).join(", ")}</span>{" "}
                      <span className={c.error ? "text-fail" : "text-muted"}>{c.error ?? `${number(c.duration_ms)} ms`}</span></summary>
                    {c.result && <pre className="mt-2 max-h-72 overflow-auto rounded-md bg-paper p-3 text-xs whitespace-pre-wrap wrap-anywhere">{c.result}</pre>}
                  </details>
                ))}
              </div>
            )}
            {task.text ? <div><h3 className="mb-2 font-bold">Result</h3><Markdown>{task.text}</Markdown></div>
              : !task.error && calls.length === 0 && <p className="text-sm text-muted">No result yet.</p>}
            {task.sources.length > 0 && (
              <div><h3 className="mb-1 font-bold">Sources collected</h3>
                <ul className="space-y-1 text-sm">{task.sources.map((s) => (
                  <li key={s.id}>{s.id}: {s.url && /^https?:/.test(s.url)
                    ? <a className="text-route underline" href={s.url} target="_blank" rel="noopener noreferrer nofollow">{s.title}</a> : s.title}</li>
                ))}</ul></div>
            )}
          </div>
        </Panel>
      )}

      {e.result && (
        <Panel title="Final report" actions={e.has_pdf && (
          <Button kind="primary" onClick={() => void download(`${path}/report.pdf`, `${e.workflow_name}.pdf`).catch((x: Error) => toast(x.message, "fail"))}>Download PDF</Button>)}>
          <Markdown>{e.result}</Markdown>
        </Panel>
      )}

      <Panel title="Log" flush>
        <ol className="max-h-96 overflow-y-auto px-5 py-2 text-sm">
          {e.logs.map((l) => (
            <li key={l.id} className="grid grid-cols-[6.5rem_1fr] gap-3 py-1">
              <time className="text-muted" dateTime={l.time}>{clock(l.time)}</time>
              <span className={`wrap-anywhere ${l.level === "error" ? "text-fail" : l.level === "warning" ? "text-hold-ink" : ""}`}>{l.message}</span>
            </li>
          ))}
        </ol>
      </Panel>
    </div>
  );
}
