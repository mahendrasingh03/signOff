import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useParams } from "react-router";
import { Async, Notice } from "../components/ui";
import { api, type User } from "../lib/api";
import type { Approval, Page, WorkspaceDetail } from "../lib/types";
import { RANK, WorkspaceContext } from "../lib/workspace";

const LINKS = [
  ["", "Dashboard"],
  ["workflows", "Workflows"],
  ["executions", "Executions"],
  ["approvals", "Approvals"],
  ["knowledge", "Knowledge"],
  ["agents", "Agents"],
  ["analytics", "Analytics"],
  ["team", "Team"],
  ["settings", "Settings"],
] as const;

export function WorkspaceLayout({ user, onSignOut }: { user: User; onSignOut: () => void }) {
  const { workspaceId } = useParams();
  const base = `/workspaces/${workspaceId}`;
  const home = `/w/${workspaceId}`;
  const [openAt, setOpenAt] = useState<string>();
  const { pathname } = useLocation();
  const open = openAt === pathname; // following a link closes the menu
  const workspace = useQuery({ queryKey: [base], queryFn: () => api.get<WorkspaceDetail>(base) });
  const waiting = useQuery({
    queryKey: [base, "approvals", "count"],
    queryFn: () => api.get<Page<Approval>>(`${base}/approvals?pending=true&limit=1`),
    refetchInterval: 15_000,
  });
  const data = workspace.data;
  const current = useMemo(
    () => data && { user, workspace: data, base, home, can: (role: keyof typeof RANK) => RANK[data.role] >= RANK[role] },
    [user, data, base, home],
  );

  return (
    <div className="min-h-dvh md:grid md:grid-cols-[13.5rem_1fr]">
      <aside className="bg-ink text-white md:sticky md:top-0 md:flex md:h-dvh md:flex-col">
        <div className="flex items-center justify-between px-4 py-4">
          <Link to="/" className="flex min-w-0 items-center gap-2.5" title="Switch workspace">
            <img src="/icon.svg" alt="" className="size-7 rounded ring-1 ring-white/25" />
            <span className="truncate font-bold">{data?.name ?? "Signoff"}</span>
          </Link>
          <button type="button" className="rounded px-2 py-1 text-sm font-semibold md:hidden" aria-expanded={open}
            onClick={() => setOpenAt(open ? undefined : pathname)}>Menu</button>
        </div>
        <nav aria-label="Main" className={`${open ? "block" : "hidden"} px-2 pb-3 md:block md:grow`}>
          {LINKS.map(([path, label]) => (
            <NavLink key={label} to={path ? `${home}/${path}` : home} end={!path}
              className={({ isActive }: { isActive: boolean }) =>
                `flex items-center justify-between rounded-md px-3 py-2 text-sm font-medium ${isActive ? "bg-white/15" : "text-white/80 hover:bg-white/10"}`}>
              {label}
              {label === "Approvals" && !!waiting.data?.total && (
                <span className="rounded bg-hold px-1.5 text-xs font-bold text-ink" aria-label={`${waiting.data.total} waiting`}>{waiting.data.total}</span>
              )}
            </NavLink>
          ))}
        </nav>
        <div className={`${open ? "block" : "hidden"} border-t border-white/15 px-5 py-4 text-sm md:block`}>
          <p className="truncate font-medium">{user.name}</p>
          <button type="button" onClick={onSignOut} className="text-white/75 underline underline-offset-2 hover:text-white">Sign out</button>
        </div>
      </aside>
      <main className="min-w-0 px-4 py-6 md:px-8 md:py-8">
        <div className="mx-auto max-w-6xl">
          <Async query={workspace}>{(w) => (
            <WorkspaceContext.Provider value={current ?? null}>
              {w.demo_mode && (
                <div className="mb-6"><Notice tone="active">
                  <strong>Demo mode.</strong> Research is real, but no language model is connected, so agents assemble text from
                  source sentences. Set <code>LLM_PROVIDER=openai</code> and a key for full results.
                </Notice></div>
              )}
              {current && <Outlet />}
            </WorkspaceContext.Provider>
          )}</Async>
        </div>
      </main>
    </div>
  );
}
