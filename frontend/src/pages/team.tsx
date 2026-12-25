import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { FormEvent } from "react";
import { Async, Button, Input, PageHeader, Panel, Select, useFeedback } from "../components/ui";
import { api } from "../lib/api";
import type { Role } from "../lib/types";
import { RANK, useWorkspace } from "../lib/workspace";

interface Team {
  members: { user_id: string; name: string; email: string; role: Role }[];
  invitations: { id: string; email: string; role: Role }[];
}

const ROLES = [["ADMIN", "Admin: manages people and settings"], ["MEMBER", "Member: builds, runs and approves"], ["VIEWER", "Viewer: can only look"]] as const;

export function TeamPage() {
  const { base, user, workspace, can } = useWorkspace();
  const queries = useQueryClient();
  const { toast, confirm } = useFeedback();
  const team = useQuery({ queryKey: [base, "team"], queryFn: () => api.get<Team>(`${base}/members`) });
  const change = useMutation({
    mutationFn: ({ run }: { run: () => Promise<unknown>; done: string }) => run(),
    onSuccess: (_, { done }) => {
      void queries.invalidateQueries({ queryKey: [base, "team"] });
      toast(done);
    },
    onError: (e: Error) => toast(e.message, "fail"),
  });
  const invite = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const values = Object.fromEntries(new FormData(form));
    change.mutate({ run: () => api.post(`${base}/members`, values), done: `Invitation sent to ${String(values.email)}` }, { onSuccess: () => form.reset() });
  };
  const remove = async (m: Team["members"][number]) => {
    if (await confirm({ title: `Remove ${m.name}?`, body: "They lose access at once, and their API keys stop working.", action: "Remove person" }))
      change.mutate({ run: () => api.delete(`${base}/members/${m.user_id}`), done: `${m.name} removed` });
  };
  return (
    <>
      <PageHeader title="Team">People see only the workspaces they belong to.</PageHeader>
      <div className="space-y-6">
        {can("ADMIN") && (
          <Panel title="Invite someone">
            <form onSubmit={invite} className="grid items-end gap-3 sm:grid-cols-[1fr_1fr_auto]">
              <Input label="Email" name="email" type="email" required />
              <Select label="Role" name="role" defaultValue="MEMBER">{ROLES.map(([r, label]) => <option key={r} value={r}>{label}</option>)}</Select>
              <Button type="submit" kind="primary" busy={change.isPending}>Send invitation</Button>
            </form>
          </Panel>
        )}
        <Panel title="People" flush><Async query={team}>{(t) => (
          <ul>
            {t.members.map((m) => {
              const manageable = can("ADMIN") && RANK[m.role] < RANK[workspace.role];
              return (
                <li key={m.user_id} className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3 last:border-0">
                  <div className="min-w-0"><p className="font-semibold">{m.name}{m.user_id === user.id && " (you)"}</p><p className="truncate text-sm text-muted">{m.email}</p></div>
                  {manageable ? (
                    <div className="flex items-center gap-2">
                      <select aria-label={`Role of ${m.name}`} value={m.role} className="rounded-md border border-[#9fb0c6] bg-panel px-2 py-2 text-sm"
                        onChange={(e) => change.mutate({ run: () => api.patch(`${base}/members/${m.user_id}`, { role: e.target.value }), done: "Role changed" })}>
                        {ROLES.map(([r, label]) => <option key={r} value={r}>{label.split(":")[0]}</option>)}
                      </select>
                      <Button kind="danger" onClick={() => void remove(m)}>Remove</Button>
                    </div>
                  ) : <span className="text-sm text-muted capitalize">{m.role.toLowerCase()}</span>}
                </li>
              );
            })}
            {t.invitations.map((i) => (
              <li key={i.id} className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3 last:border-0">
                <div><p className="font-semibold">{i.email}</p><p className="text-sm text-muted">Invited as {i.role.toLowerCase()}, not joined yet</p></div>
                {can("ADMIN") && <Button onClick={() => change.mutate({ run: () => api.delete(`${base}/invitations/${i.id}`), done: "Invitation withdrawn" })}>Withdraw</Button>}
              </li>
            ))}
          </ul>
        )}</Async></Panel>
      </div>
    </>
  );
}
