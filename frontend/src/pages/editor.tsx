import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Background, Controls, Handle, MarkerType, Position, ReactFlow,
  type Connection, type Edge, type EdgeChange, type Node, type NodeChange, type NodeProps,
} from "@xyflow/react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { Async, Button, Checkbox, Input, Notice, PageHeader, Panel, Select, TextArea, useFeedback } from "../components/ui";
import { api } from "../lib/api";
import { autoLayout, STEP_HEIGHT, STEP_WIDTH } from "../lib/layout";
import { STEP_NAMES, TOOL_NAMES, TOOLS, type Definition, type Problem, type Step, type StepType, type Workflow } from "../lib/types";
import { useWorkspace } from "../lib/workspace";
import { useRunWorkflow } from "./workflows";

type StepNode = Node<{ step: Step; problem: boolean }, "step">;

function StepCard({ data: { step, problem }, selected }: NodeProps<StepNode>) {
  const human = step.type === "approval" || step.type === "email";
  return (
    <div className={`flex h-full flex-col justify-center rounded-md border-2 bg-panel px-3 text-left ${selected ? "border-route" : problem ? "border-fail" : "border-line"}`}>
      <Handle type="target" position={Position.Left} />
      <p className={`w-fit text-xs font-semibold ${human ? "rounded bg-hold-soft px-1.5 text-hold-ink" : "text-route"}`}>{STEP_NAMES[step.type]}</p>
      <p className="line-clamp-2 text-sm leading-snug font-bold">{step.name}</p>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
const nodeTypes = { step: StepCard };

export function EditorPage() {
  const { workflowId } = useParams();
  const { base } = useWorkspace();
  const [version, setVersion] = useState<number>();
  const path = `${base}/workflows/${workflowId}`;
  const workflow = useQuery({
    queryKey: [base, "workflow", workflowId, version ?? "latest"],
    queryFn: () => api.get<Workflow>(version ? `${path}?version=${version}` : path),
    refetchOnWindowFocus: false, // must not replace unsaved edits
    staleTime: Infinity,
    gcTime: 0, // always open on the newest version, never on a cached one
  });
  return (
    <Async query={workflow}>{(w) => (
      <Editor key={`${w.id}-${version ?? "latest"}`} workflow={w} path={path} version={version} onVersion={setVersion} />
    )}</Async>
  );
}

function Editor({ workflow, path, version, onVersion }: {
  workflow: Workflow; path: string; version?: number; onVersion: (version?: number) => void;
}) {
  const { base, home, can } = useWorkspace();
  const editable = can("MEMBER");
  const navigate = useNavigate();
  const queries = useQueryClient();
  const { toast, confirm } = useFeedback();
  const run = useRunWorkflow();
  const [name, setName] = useState(workflow.name);
  const [definition, setDefinition] = useState<Definition>(() => {
    const auto = autoLayout(workflow.definition.nodes);
    return { ...workflow.definition, nodes: workflow.definition.nodes.map((n) => ({ ...n, position: n.position ?? auto[n.id]! })) };
  });
  const [saved, setSaved] = useState(() => JSON.stringify([workflow.name, definition]));
  const [selected, setSelected] = useState<string | null>(null);
  const [problems, setProblems] = useState<Problem[]>(workflow.problems);
  const changed = version !== undefined || JSON.stringify([name, definition]) !== saved;

  useEffect(() => {
    if (!changed) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    addEventListener("beforeunload", warn);
    return () => removeEventListener("beforeunload", warn);
  }, [changed]);

  const versions = useQuery({ queryKey: [base, "versions", workflow.id, workflow.version], queryFn: () => api.get<{ version: number }[]>(`${path}/versions`) });
  const save = useMutation({
    mutationFn: () => api.patch<Workflow>(path, { name, definition }),
    onSuccess: (w) => {
      setSaved(JSON.stringify([name, definition]));
      setProblems(w.problems);
      queries.setQueryData([base, "workflow", workflow.id, "latest"], { ...w, definition });
      void queries.invalidateQueries({ queryKey: [base, "workflows"] });
      void queries.invalidateQueries({ queryKey: [base, "versions"] });
      if (version !== undefined) onVersion(undefined);
    },
    onError: (e: Error) => toast(e.message, "fail"),
  });

  const update = (id: string, change: Partial<Step>) =>
    setDefinition((d) => ({ ...d, nodes: d.nodes.map((n) => (n.id === id ? { ...n, ...change } : n)) }));

  const remove = (ids: string[]) => {
    setDefinition((d) => ({
      ...d,
      nodes: d.nodes.filter((n) => !ids.includes(n.id)).map((n) => ({ ...n, depends_on: n.depends_on.filter((x) => !ids.includes(x)) })),
    }));
    setSelected(null);
  };

  const add = (type: StepType) => {
    let number = 1;
    while (definition.nodes.some((n) => n.id === `${type}_${number}`)) number++;
    const id = `${type}_${number}`;
    const after = definition.nodes.find((n) => n.id === selected) ?? definition.nodes.at(-1);
    const from = after?.position ?? { x: -310, y: 0 };
    const step: Step = {
      id, type, name: STEP_NAMES[type], instructions: "", when: "approved", max_retries: 2, timeout_seconds: 180, email_to: null,
      depends_on: after && type !== "research" ? [after.id] : [],
      tools: type === "research" ? ["web_search", "read_url"] : [],
      position: type === "research" ? { x: 0, y: definition.nodes.length * (STEP_HEIGHT + 36) } : { x: from.x + STEP_WIDTH + 80, y: from.y },
    };
    setDefinition({ ...definition, nodes: [...definition.nodes, step] });
    setSelected(id);
  };

  const nodes = useMemo<StepNode[]>(() => definition.nodes.map((step) => ({
    id: step.id, type: "step", position: step.position!, width: STEP_WIDTH, height: STEP_HEIGHT, selected: step.id === selected,
    data: { step, problem: problems.some((p) => p.node_id === step.id) },
  })), [definition.nodes, selected, problems]);
  const edges = useMemo<Edge[]>(() => definition.nodes.flatMap((step) => step.depends_on.map((from) => ({
    id: `${from}>${step.id}`, source: from, target: step.id, markerEnd: { type: MarkerType.ArrowClosed },
    label: step.when === "approved" ? undefined : `if ${step.when}`,
  }))), [definition.nodes]);

  const onNodesChange = (changes: NodeChange<StepNode>[]) => {
    for (const c of changes) {
      if (c.type === "position" && c.position) update(c.id, { position: c.position });
      if (c.type === "select" && c.selected) setSelected(c.id);
    }
    const removed = changes.flatMap((c) => (c.type === "remove" ? [c.id] : []));
    if (removed.length) remove(removed);
  };
  const onEdgesChange = (changes: EdgeChange[]) => {
    for (const c of changes) {
      if (c.type !== "remove") continue;
      const [from, to] = c.id.split(">");
      const step = definition.nodes.find((n) => n.id === to);
      if (step) update(step.id, { depends_on: step.depends_on.filter((d) => d !== from) });
    }
  };
  const onConnect = ({ source, target }: Connection) => {
    const step = definition.nodes.find((n) => n.id === target);
    if (step && source !== target && !step.depends_on.includes(source)) update(step.id, { depends_on: [...step.depends_on, source] });
  };

  const saveAndRun = async () => {
    try {
      const w = changed ? await save.mutateAsync() : null;
      if ((w?.problems ?? problems).length === 0) run.mutate(workflow.id);
      else toast("Fix the problems shown, then run it.", "fail");
    } catch {
      // The save already reported its error.
    }
  };
  const leave = async () => {
    if (!changed || (await confirm({ title: "Discard your changes?", body: "Edits since the last save will be lost.", action: "Discard changes" }))) navigate(`${home}/workflows`);
  };

  const step = definition.nodes.find((n) => n.id === selected);
  const nameOf = (id: string) => definition.nodes.find((n) => n.id === id)?.name ?? id;

  return (
    <>
      <PageHeader title={name || "Untitled workflow"} actions={
        <>
          <Button onClick={() => void leave()}>Back</Button>
          {editable && <Button busy={save.isPending} disabled={!changed} onClick={() => save.mutate(undefined, { onSuccess: () => toast("Workflow saved") })}>Save</Button>}
          {editable && <Button kind="primary" busy={run.isPending} onClick={() => void saveAndRun()}>{changed ? "Save and run" : "Run"}</Button>}
        </>
      }>
        {version ? `Viewing version ${version}. Saving makes it the newest version.` : changed ? "You have unsaved changes." : `Version ${workflow.version}, saved.`}
      </PageHeader>

      {problems.length > 0 && (
        <div className="mb-4"><Notice tone="fail">
          <p className="font-semibold">Fix this before running:</p>
          <ul className="list-disc pl-5">{problems.map((p, i) => <li key={i}>{p.node_id && <strong>{nameOf(p.node_id)}: </strong>}{p.message}</li>)}</ul>
        </Notice></div>
      )}

      <div className="grid items-start gap-5 xl:grid-cols-[1fr_21rem]">
        <section className="overflow-hidden rounded-md border border-line bg-panel">
          {editable && (
            <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2.5">
              <span className="text-sm font-semibold">Add a step:</span>
              {(Object.keys(STEP_NAMES) as StepType[]).map((t) => (
                <button key={t} type="button" onClick={() => add(t)} className="rounded bg-route-soft px-2.5 py-1 text-sm font-medium text-[#174fa5] hover:brightness-95">{STEP_NAMES[t]}</button>
              ))}
            </div>
          )}
          <div className="h-[30rem]" data-testid="canvas">
            <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
              onConnect={onConnect} onPaneClick={() => setSelected(null)} nodesDraggable={editable} nodesConnectable={editable}
              deleteKeyCode={editable ? ["Backspace", "Delete"] : null} fitView minZoom={0.3}>
              <Background />
              <Controls showInteractive={false} />
            </ReactFlow>
          </div>
          <p className="border-t border-line px-4 py-2 text-xs text-muted">Steps in the same column can run at the same time. Drag between the dots to connect steps.</p>
        </section>

        <fieldset disabled={!editable} className="min-w-0">
          {step ? (
            <Panel title="Step" actions={editable && <Button kind="danger" onClick={() => remove([step.id])}>Remove step</Button>}>
              <StepForm step={step} others={definition.nodes.filter((n) => n.id !== step.id)} onChange={(c) => update(step.id, c)} />
            </Panel>
          ) : (
            <Panel title="Workflow">
              <div className="space-y-4">
                <Input label="Name" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} />
                <TextArea label="Goal" hint="Every agent sees this." value={definition.goal} maxLength={4000} rows={5} onChange={(e) => setDefinition({ ...definition, goal: e.target.value })} />
                <NumberField label="Token limit for one run" min={1000} max={2_000_000} value={definition.limits.max_tokens}
                  onChange={(max_tokens) => setDefinition({ ...definition, limits: { ...definition.limits, max_tokens } })} />
                <NumberField label="Time limit in seconds" hint="Waiting for people does not count." min={30} max={7200} value={definition.limits.timeout_seconds}
                  onChange={(timeout_seconds) => setDefinition({ ...definition, limits: { ...definition.limits, timeout_seconds } })} />
                <NumberField label="Corrections a reviewer may ask for" min={0} max={5} value={definition.limits.max_revisions}
                  onChange={(max_revisions) => setDefinition({ ...definition, limits: { ...definition.limits, max_revisions } })} />
                {(versions.data?.length ?? 0) > 1 && (
                  <Select label="Version" value={version ?? versions.data![0]!.version} onChange={(e) => {
                    const chosen = Number(e.target.value);
                    onVersion(chosen === versions.data![0]!.version ? undefined : chosen);
                  }}>{versions.data!.map((v) => <option key={v.version} value={v.version}>Version {v.version}</option>)}</Select>
                )}
                <p className="text-sm text-muted">Select a step to change it.</p>
              </div>
            </Panel>
          )}
        </fieldset>
      </div>
    </>
  );
}

function NumberField({ value, onChange, ...rest }: { label: string; hint?: string; min: number; max: number; value: number; onChange: (value: number) => void }) {
  return <Input type="number" value={value} {...rest} onChange={(e) => onChange(Number(e.target.value))} />;
}

function StepForm({ step, others, onChange }: { step: Step; others: Step[]; onChange: (change: Partial<Step>) => void }) {
  const toggle = (list: string[], item: string, on: boolean) => (on ? [...list, item] : list.filter((x) => x !== item));
  const afterGate = others.some((o) => step.depends_on.includes(o.id) && (o.type === "review" || o.type === "approval"));
  return (
    <div className="space-y-4">
      <Input label="Name" value={step.name} maxLength={80} onChange={(e) => onChange({ name: e.target.value })} />
      <TextArea label="Instructions" value={step.instructions} maxLength={4000} rows={5} onChange={(e) => onChange({ instructions: e.target.value })} />
      {step.type === "email" && (
        <Input label="Send to" type="email" value={step.email_to ?? ""} hint="A person approves the exact message before it is sent."
          onChange={(e) => onChange({ email_to: e.target.value || null })} />
      )}
      {TOOLS[step.type].length > 0 && (
        <fieldset><legend className="mb-1 text-sm font-semibold">Tools</legend>
          {TOOLS[step.type].map((t) => <Checkbox key={t} label={TOOL_NAMES[t]!} checked={step.tools.includes(t)} onChange={(e) => onChange({ tools: toggle(step.tools, t, e.target.checked) })} />)}
        </fieldset>
      )}
      {others.length > 0 && (
        <fieldset><legend className="mb-1 text-sm font-semibold">Runs after</legend>
          {others.map((o) => <Checkbox key={o.id} label={o.name} checked={step.depends_on.includes(o.id)} onChange={(e) => onChange({ depends_on: toggle(step.depends_on, o.id, e.target.checked) })} />)}
        </fieldset>
      )}
      {(afterGate || step.when !== "approved") && (
        <Select label="Run this step" value={step.when} onChange={(e) => onChange({ when: e.target.value as Step["when"] })}>
          <option value="approved">If the review or approval passed</option>
          <option value="rejected">If it was rejected</option>
          <option value="always">In both cases</option>
        </Select>
      )}
      {step.type !== "approval" && (
        <div className="grid grid-cols-2 gap-3">
          <NumberField label="Retries" min={0} max={5} value={step.max_retries} onChange={(max_retries) => onChange({ max_retries })} />
          <NumberField label="Time limit (s)" min={10} max={900} value={step.timeout_seconds} onChange={(timeout_seconds) => onChange({ timeout_seconds })} />
        </div>
      )}
    </div>
  );
}
