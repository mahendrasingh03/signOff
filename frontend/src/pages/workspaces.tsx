import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { Async, Button, Empty, Input, Notice, PageHeader, Panel, useFeedback } from "../components/ui";
import { api, type User } from "../lib/api";
import type { Workspace } from "../lib/types";

export function WorkspacesPage({ user, onSignOut }: { user: User; onSignOut: () => void }) {
  const list = useQuery({ queryKey: ["workspaces"], queryFn: () => api.get<Workspace[]>("/workspaces") });
  const navigate = useNavigate();
  const queries = useQueryClient();
  const { toast } = useFeedback();
  const create = useMutation({
    mutationFn: (name: string) => api.post<Workspace>("/workspaces", { name }),
    onSuccess: (made) => {
      void queries.invalidateQueries({ queryKey: ["workspaces"] });
      navigate(`/w/${made.id}`);
    },
    onError: (error: Error) => toast(error.message, "fail"),
  });
  return (
    <main className="mx-auto max-w-2xl px-4 py-12">
      <PageHeader title="Choose a workspace" actions={<Button onClick={onSignOut}>Sign out</Button>}>
        Signed in as {user.email}. A workspace holds its own workflows, documents and team.
      </PageHeader>
      <Panel flush>
        <Async query={list}>{(items) => items.length === 0
          ? <Empty title="No workspaces yet">Create your first one below. You can invite your team afterwards.</Empty>
          : <ul>{items.map((w) => (
              <li key={w.id} className="border-b border-line last:border-0">
                <Link to={`/w/${w.id}`} className="flex justify-between gap-4 px-5 py-4 hover:bg-route-soft">
                  <span className="font-semibold">{w.name}</span><span className="text-sm text-muted">{w.role.toLowerCase()}</span>
                </Link>
              </li>
            ))}</ul>}
        </Async>
      </Panel>
      <form className="mt-6 flex items-end gap-3" onSubmit={(e: FormEvent<HTMLFormElement>) => {
        e.preventDefault();
        create.mutate(String(new FormData(e.currentTarget).get("name")));
      }}>
        <div className="grow"><Input label="New workspace name" name="name" maxLength={80} required /></div>
        <Button type="submit" kind="primary" busy={create.isPending}>Create workspace</Button>
      </form>
    </main>
  );
}

export function InvitePage() {
  const token = new URLSearchParams(useLocation().hash.slice(1)).get("token") ?? "";
  const navigate = useNavigate();
  const queries = useQueryClient();
  const accept = useMutation({
    mutationFn: () => api.post<{ workspace_id: string }>("/invitations/accept", { token }),
    onSuccess: (joined) => {
      void queries.invalidateQueries({ queryKey: ["workspaces"] });
      navigate(`/w/${joined.workspace_id}`);
    },
  });
  return (
    <main className="mx-auto max-w-lg px-4 py-24">
      <PageHeader title="Join a workspace">You were invited to work with a team on Signoff.</PageHeader>
      {accept.error && <div className="mb-4"><Notice tone="fail">{accept.error.message}</Notice></div>}
      <Button kind="primary" busy={accept.isPending} onClick={() => accept.mutate()}>Join workspace</Button>
    </main>
  );
}
