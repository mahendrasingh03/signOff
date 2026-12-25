import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Async, Empty, PageHeader, Panel, Select } from "../components/ui";
import { api } from "../lib/api";
import { compact, duration, money, number } from "../lib/format";
import { STEP_NAMES, type StepType } from "../lib/types";
import { useWorkspace } from "../lib/workspace";

interface Day { day: string; input_tokens: number; output_tokens: number; cost_usd: string }
interface Usage { daily: Day[]; models: { model: string; calls: number; input_tokens: number; output_tokens: number; cost_usd: string | null }[] }
interface Performance { agent: StepType; runs: number; completed: number; failed: number; retries: number; corrections: number; average_seconds: string | null; tokens: number }

const dayLabel = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });

function niceCeiling(value: number): number {
  const power = 10 ** Math.floor(Math.log10(value || 1));
  return power * ([1, 2, 5, 10].find((m) => m * power >= value) ?? 10);
}

/** Tokens per day. One series, so the title names it and no legend is needed. */
function TokenChart({ days }: { days: Day[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const totals = days.map((d) => Number(d.input_tokens) + Number(d.output_tokens));
  const top = niceCeiling(Math.max(...totals, 1));
  const every = Math.ceil(days.length / 7);
  const shown = hover === null ? undefined : days[hover];
  return (
    <div>
      <p className="h-6 text-sm" aria-live="polite">
        {shown ? <><strong>{dayLabel(shown.day)}</strong>: {number(shown.input_tokens)} in, {number(shown.output_tokens)} out, {money(shown.cost_usd)}</>
          : <span className="text-muted">Point at a day for details.</span>}
      </p>
      <div className="mt-2 grid grid-cols-[3rem_1fr] gap-x-2 text-xs text-muted">
        <div className="flex h-52 flex-col justify-between text-right">{[1, 0.5, 0].map((f) => <span key={f} className="-my-2">{compact(top * f)}</span>)}</div>
        <div className="relative flex h-52 items-stretch border-b border-muted" onMouseLeave={() => setHover(null)}>
          {[0, 50].map((y) => <span key={y} className="absolute inset-x-0 border-t border-line" style={{ top: `${y}%` }} />)}
          {days.map((d, i) => (
            <button key={d.day} type="button" aria-label={`${dayLabel(d.day)}: ${number(totals[i]!)} tokens`} onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)}
              className="relative flex grow basis-0 items-end justify-center px-px">
              <span className={`w-full max-w-7 rounded-t ${hover === i ? "bg-ink" : "bg-route"}`} style={{ height: `${(totals[i]! / top) * 100}%` }} />
            </button>
          ))}
        </div>
        <span />
        <div className="flex pt-1.5">{days.map((d, i) => <span key={d.day} className="grow basis-0 text-center whitespace-nowrap">{(days.length - 1 - i) % every === 0 ? dayLabel(d.day) : ""}</span>)}</div>
      </div>
    </div>
  );
}

function DataTable({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <div className="overflow-x-auto"><table className="w-full text-sm">
      <thead><tr>{head.map((h, i) => <th key={h} className={`border-b border-line px-5 py-3 font-semibold text-muted ${i ? "text-right" : "text-left"}`}>{h}</th>)}</tr></thead>
      <tbody>{rows.map((r) => <tr key={r[0]} className="border-b border-line last:border-0">{r.map((c, i) => <td key={i} className={`px-5 py-2.5 ${i ? "text-right tabular-nums" : "font-semibold"}`}>{c}</td>)}</tr>)}</tbody>
    </table></div>
  );
}

export function AnalyticsPage() {
  const { base } = useWorkspace();
  const [days, setDays] = useState("14");
  const usage = useQuery({ queryKey: [base, "usage", days], queryFn: () => api.get<Usage>(`${base}/analytics/usage?days=${days}`) });
  const agents = useQuery({ queryKey: [base, "performance"], queryFn: () => api.get<Performance[]>(`${base}/analytics/agent-performance`) });
  return (
    <>
      <PageHeader title="Analytics" actions={
        <Select label="Period for the chart" value={days} onChange={(e) => setDays(e.target.value)}>
          {["7", "14", "30", "90"].map((d) => <option key={d} value={d}>Last {d} days</option>)}
        </Select>}>
        Costs are estimates from the prices set in MODEL_PRICING. Days are in UTC.
      </PageHeader>
      <div className="space-y-6">
        <Panel title="Tokens per day"><Async query={usage}>{(u) => <TokenChart days={u.daily} />}</Async></Panel>
        <Panel title="Agents" flush><Async query={agents}>{(list) => list.length === 0 ? <Empty title="No agent has run yet">Figures appear after the first execution.</Empty>
          : <DataTable head={["Agent", "Runs", "Completed", "Failed", "Retries", "Corrections", "Average time", "Tokens"]}
              rows={list.map((a) => [STEP_NAMES[a.agent], a.runs, a.completed, a.failed, a.retries, a.corrections, duration(a.average_seconds), number(a.tokens)])} />}</Async></Panel>
        <Panel title="Models" flush><Async query={usage}>{(u) => u.models.length === 0 ? <Empty title="No model calls yet">Usage per model appears here.</Empty>
          : <DataTable head={["Model", "Calls", "Tokens in", "Tokens out", "Estimated cost"]}
              rows={u.models.map((m) => [m.model, m.calls, number(m.input_tokens), number(m.output_tokens), m.cost_usd === null ? "No price set" : money(m.cost_usd)])} />}</Async></Panel>
      </div>
    </>
  );
}
