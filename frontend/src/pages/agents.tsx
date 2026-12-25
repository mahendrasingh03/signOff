import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Async, Button, Checkbox, Input, PageHeader, Panel, TextArea, useFeedback } from "../components/ui";
import { api } from "../lib/api";
import { TOOL_NAMES, type Agent } from "../lib/types";
import { useWorkspace } from "../lib/workspace";

export function AgentsPage() {
  const { base } = useWorkspace();
  const agents = useQuery({ queryKey: [base, "agents"], queryFn: () => api.get<Agent[]>(`${base}/agents`) });
  return (
    <>
      <PageHeader title="Agents">These settings apply to every workflow here. A running execution keeps the settings it started with.</PageHeader>
      <Async query={agents}>{(list) => <div className="grid gap-5 lg:grid-cols-2">{list.map((a) => <AgentForm key={a.id} agent={a} />)}</div>}</Async>
    </>
  );
}

function AgentForm({ agent }: { agent: Agent }) {
  const { base, workspace, can } = useWorkspace();
  const queries = useQueryClient();
  const { toast } = useFeedback();
  const [form, setForm] = useState({ instructions: agent.instructions, model: agent.model ?? "", tools: agent.tools });
  const save = useMutation({
    mutationFn: () => api.patch(`${base}/agents/${agent.id}`, form),
    onSuccess: () => {
      void queries.invalidateQueries({ queryKey: [base, "agents"] });
      toast(`${agent.name} saved`);
    },
    onError: (e: Error) => toast(e.message, "fail"),
  });
  const changed = JSON.stringify(form) !== JSON.stringify({ instructions: agent.instructions, model: agent.model ?? "", tools: agent.tools });
  return (
    <Panel title={agent.name}>
      <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        <fieldset disabled={!can("ADMIN")} className="space-y-4">
          <TextArea label="Standing instructions" value={form.instructions} maxLength={4000} onChange={(e) => setForm({ ...form, instructions: e.target.value })} />
          <Input label="Model" value={form.model} placeholder={workspace.default_model} hint={`Leave empty to use ${workspace.default_model}.`} onChange={(e) => setForm({ ...form, model: e.target.value })} />
          {agent.available_tools.length > 0 && (
            <fieldset><legend className="mb-1 text-sm font-semibold">Allowed tools</legend>
              {agent.available_tools.map((t) => (
                <Checkbox key={t} label={TOOL_NAMES[t] ?? t} checked={form.tools.includes(t)}
                  onChange={(e) => setForm({ ...form, tools: e.target.checked ? [...form.tools, t] : form.tools.filter((x) => x !== t) })} />
              ))}
            </fieldset>
          )}
          {can("ADMIN") && <Button type="submit" kind="primary" disabled={!changed} busy={save.isPending}>Save agent</Button>}
        </fieldset>
      </form>
    </Panel>
  );
}
