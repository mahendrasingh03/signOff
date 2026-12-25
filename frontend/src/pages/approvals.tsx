import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ApprovalCard } from "../components/approval";
import { Async, Empty, PageHeader, Pager, Panel } from "../components/ui";
import { api } from "../lib/api";
import type { Approval, Page } from "../lib/types";
import { useWorkspace } from "../lib/workspace";

export function ApprovalsPage() {
  const { base } = useWorkspace();
  const [offset, setOffset] = useState(0);
  const list = useQuery({
    queryKey: [base, "approvals", offset],
    queryFn: () => api.get<Page<Approval>>(`${base}/approvals?limit=10&offset=${offset}`),
    refetchInterval: 10_000,
  });
  return (
    <>
      <PageHeader title="Approvals">Agents stop here before anything leaves the workspace. What you see is exactly what will be sent.</PageHeader>
      <Async query={list}>{(page) => page.items.length === 0
        ? <Panel flush><Empty title="Nothing to decide">Workflows with an approval or email step will ask for your decision here.</Empty></Panel>
        : <div className="space-y-4">{page.items.map((a) => <ApprovalCard key={a.id} approval={a} linked />)}<Pager {...page} onChange={setOffset} /></div>}
      </Async>
    </>
  );
}
