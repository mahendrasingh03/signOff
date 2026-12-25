import { useEffect, useState } from "react";
import { duration } from "../lib/format";
import { STEP_NAMES, type Execution, type Task } from "../lib/types";

const BAR: Record<Task["status"], string> = {
  RUNNING: "bg-route working",
  WAITING: "bg-hold",
  COMPLETED: "bg-route",
  FAILED: "bg-fail",
  SKIPPED: "bg-line",
};

/** One row per step on a shared time axis, so work that overlapped is visible as overlap. */
export function Timeline({ execution, selected, onSelect }: {
  execution: Execution; selected: string | null; onSelect: (key: string) => void;
}) {
  const live = execution.tasks.some((t) => t.status === "RUNNING");
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(timer);
  }, [live]);

  // Time spent waiting for a person would squeeze the real work flat, so it is cut out.
  const spans = execution.tasks
    .filter((t) => t.started_at)
    .map((t) => {
      const start = Date.parse(t.started_at!);
      const human = t.type === "approval" || t.type === "email";
      const end = human ? start : t.finished_at ? Date.parse(t.finished_at) : Math.max(now, start);
      return { task: t, start, end, human };
    });
  const work = spans.filter((s) => !s.human);
  const first = Math.min(...spans.map((s) => s.start));
  const last = Math.max(first + 1, ...work.map((s) => s.end));
  const percent = (time: number) => Math.min(100, Math.max(0, ((time - first) / (last - first)) * 100));
  const begun = new Set(execution.tasks.map((t) => t.node_id));
  const todo = execution.definition.nodes.filter((n) => !begun.has(n.id));

  return (
    <div className="overflow-x-auto">
      <ol className="min-w-xl">
        {spans.map(({ task, start, end, human }) => {
          const key = `${task.node_id}:${task.revision}`;
          const left = human ? 0 : percent(start);
          return (
            <li key={key}>
              <button type="button" onClick={() => onSelect(key)} aria-pressed={selected === key}
                className={`grid w-full grid-cols-[14rem_1fr_5.5rem] items-center gap-4 border-b border-line px-5 py-2.5 text-left ${selected === key ? "bg-route-soft" : "hover:bg-paper"}`}>
                <span className="min-w-0">
                  <span className="block truncate text-sm font-semibold">{task.name}{task.revision > 0 && ` (correction ${task.revision})`}</span>
                  <span className="text-xs text-muted">{STEP_NAMES[task.type]}{task.outcome && `, ${task.outcome}`}{task.attempts > 1 && `, ${task.attempts} attempts`}</span>
                </span>
                {human
                  ? <span className="text-sm font-semibold text-hold-ink">
                      <span className={task.status === "WAITING" ? "rounded bg-hold px-2 py-1 text-ink" : "rounded bg-hold-soft px-2 py-1"}>
                        {task.status === "WAITING" ? "Waiting for a person" : task.status === "RUNNING" ? "Drafting" : task.status === "FAILED" ? "Failed" : "Decided by a person"}
                      </span></span>
                  : <span className="relative h-5 rounded-sm bg-paper">
                      <span className={`absolute inset-y-0 rounded-sm ${BAR[task.status]}`} style={{ left: `${left}%`, width: `max(4px, ${percent(end) - left}%)` }} />
                    </span>}
                <span className="text-right text-sm text-muted">{human ? "" : duration((end - start) / 1000)}</span>
              </button>
            </li>
          );
        })}
        {todo.map((n) => {
          const skipped = execution.status === "COMPLETED";
          return (
            <li key={n.id} className="grid grid-cols-[14rem_1fr] items-center gap-4 border-b border-line px-5 py-2.5 text-sm text-muted">
              <span className="truncate">{n.name}</span><span>{skipped ? "Skipped" : "Not started"}</span>
            </li>
          );
        })}
        {execution.tasks.filter((t) => !t.started_at).map((t) => (
          <li key={t.node_id} className="grid grid-cols-[14rem_1fr] items-center gap-4 border-b border-line px-5 py-2.5 text-sm text-muted">
            <span className="truncate">{t.name}</span><span>Skipped</span>
          </li>
        ))}
      </ol>
    </div>
  );
}
