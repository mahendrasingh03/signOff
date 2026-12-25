import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Async, Button, Empty, Input, Notice, PageHeader, Pager, Panel, useFeedback } from "../components/ui";
import { api } from "../lib/api";
import { ago, dateTime, number } from "../lib/format";
import type { Page } from "../lib/types";
import { useWorkspace } from "../lib/workspace";
import { describe } from "./dashboard";

interface Key { id: string; name: string; prefix: string; last_used_at: string | null; created_at: string }
interface Entry { id: string; action: string; target: string; user: string | null; created_at: string }

export function SettingsPage() {
  const { base, workspace, can } = useWorkspace();
  const queries = useQueryClient();
  const { toast } = useFeedback();
  const save = useMutation({
    mutationFn: (body: object) => api.patch(base, body),
    onSuccess: () => { void queries.invalidateQueries({ queryKey: [base] }); void queries.invalidateQueries({ queryKey: ["workspaces"] }); toast("Settings saved"); },
    onError: (e: Error) => toast(e.message, "fail"),
  });
  const used = Math.min(100, (workspace.tokens_this_month / Math.max(1, workspace.monthly_token_limit)) * 100);
  return (
    <>
      <PageHeader title="Settings" />
      <div className="space-y-6">
        <Panel title="Workspace">
          <form className="space-y-4" onSubmit={(e: FormEvent<HTMLFormElement>) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            save.mutate({ name: form.get("name"), monthly_token_limit: Number(form.get("limit")) });
          }}>
            <fieldset disabled={!can("ADMIN")} className="grid gap-4 sm:grid-cols-2">
              <Input label="Name" name="name" defaultValue={workspace.name} maxLength={80} required />
              <Input label="Monthly token limit" name="limit" type="number" min={0} defaultValue={workspace.monthly_token_limit} hint="Runs stop when the workspace reaches it." required />
            </fieldset>
            <div>
              <p className="text-sm">{number(workspace.tokens_this_month)} of {number(workspace.monthly_token_limit)} tokens used this month</p>
              <div className="mt-1.5 h-2 max-w-md overflow-hidden rounded bg-paper"><div className={`h-full ${used >= 90 ? "bg-fail" : "bg-route"}`} style={{ width: `${used}%` }} /></div>
            </div>
            {can("ADMIN") && <Button type="submit" kind="primary" busy={save.isPending}>Save settings</Button>}
          </form>
        </Panel>
        {can("ADMIN") && <><ApiKeys /><AuditLog /></>}
      </div>
    </>
  );
}

function ApiKeys() {
  const { base } = useWorkspace();
  const queries = useQueryClient();
  const { toast, confirm } = useFeedback();
  const [secret, setSecret] = useState<string>();
  const keys = useQuery({ queryKey: [base, "keys"], queryFn: () => api.get<Key[]>(`${base}/api-keys`) });
  const reload = () => void queries.invalidateQueries({ queryKey: [base, "keys"] });
  const create = useMutation({ mutationFn: (name: string) => api.post<{ key: string }>(`${base}/api-keys`, { name }), onSuccess: (k) => { setSecret(k.key); reload(); }, onError: (e: Error) => toast(e.message, "fail") });
  const revoke = useMutation({ mutationFn: (id: string) => api.delete(`${base}/api-keys/${id}`), onSuccess: () => { reload(); toast("API key revoked"); }, onError: (e: Error) => toast(e.message, "fail") });
  return (
    <Panel title="API keys" flush>
      <div className="space-y-4 border-b border-line px-5 py-4">
        <p className="max-w-[70ch] text-sm text-muted">For scripts and MCP clients. A key can start workflows and read results, but it can never approve anything.</p>
        <form className="flex items-end gap-2" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); create.mutate(String(new FormData(e.currentTarget).get("name"))); e.currentTarget.reset(); }}>
          <div className="grow"><Input label="Key name" name="name" maxLength={80} placeholder="Nightly report script" required /></div>
          <Button type="submit" busy={create.isPending}>Create key</Button>
        </form>
        {secret && <Notice tone="ok" actions={<Button onClick={() => void navigator.clipboard.writeText(secret).then(() => toast("Key copied"), () => toast("Select the key and copy it by hand", "fail"))}>Copy</Button>}>
          <p className="font-semibold">Copy this key now. It is not shown again.</p><code className="break-all">{secret}</code></Notice>}
      </div>
      <Async query={keys}>{(list) => list.length === 0 ? <Empty title="No API keys">Create one to run workflows from your own code.</Empty>
        : <ul>{list.map((k) => (
            <li key={k.id} className="flex items-center justify-between gap-3 border-b border-line px-5 py-3 last:border-0">
              <div><p className="font-semibold">{k.name}</p><p className="text-sm text-muted">Starts with {k.prefix}, {k.last_used_at ? `last used ${ago(k.last_used_at)}` : "never used"}</p></div>
              <Button kind="danger" onClick={() => void confirm({ title: `Revoke “${k.name}”?`, body: "Anything using this key stops working at once.", action: "Revoke key" }).then((yes) => yes && revoke.mutate(k.id))}>Revoke</Button>
            </li>
          ))}</ul>}
      </Async>
    </Panel>
  );
}

function AuditLog() {
  const { base } = useWorkspace();
  const [offset, setOffset] = useState(0);
  const log = useQuery({ queryKey: [base, "audit", offset], queryFn: () => api.get<Page<Entry>>(`${base}/audit-logs?offset=${offset}`) });
  return (
    <Panel title="Audit log" flush>
      <Async query={log}>{(page) => (
        <>
          <ul className="px-5 py-2 text-sm">{page.items.map((a) => (
            <li key={a.id} className="flex flex-wrap justify-between gap-x-4 py-1.5"><span className="wrap-anywhere"><strong>{a.user ?? "Deleted user"}</strong> {describe(a.action)} {a.target}</span><span className="text-muted">{dateTime(a.created_at)}</span></li>
          ))}</ul>
          <Pager {...page} onChange={setOffset} />
        </>
      )}</Async>
    </Panel>
  );
}
