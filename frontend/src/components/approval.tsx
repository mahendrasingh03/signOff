import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "../lib/api";
import { ago, dateTime } from "../lib/format";
import type { Approval } from "../lib/types";
import { useWorkspace } from "../lib/workspace";
import { Markdown } from "./markdown";
import { Badge, Button, Input, useFeedback } from "./ui";

export function ApprovalCard({ approval: a, onDecided, linked }: { approval: Approval; onDecided?: () => void; linked?: boolean }) {
  const { base, home, can } = useWorkspace();
  const queries = useQueryClient();
  const { toast } = useFeedback();
  const [comment, setComment] = useState("");
  const pending = a.status === "PENDING";
  const email = a.payload.kind === "email";
  const decide = useMutation({
    mutationFn: (action: "approve" | "reject") => api.post(`${base}/approvals/${a.id}/${action}`, { comment: comment || null }),
    onSuccess: (_, action) => {
      toast(action === "approve" ? (email ? "Approved. The email is being sent." : "Approved. The work continues.") : "Rejected");
      onDecided?.();
    },
    onError: (e: Error) => toast(e.message, "fail"),
    onSettled: () => void queries.invalidateQueries({ queryKey: [base, "approvals"] }),
  });
  return (
    <article className={`rounded-md border bg-panel ${pending ? "border-2 border-hold" : "border-line"}`}>
      <header className={`flex flex-wrap items-center justify-between gap-3 px-5 py-3 ${pending ? "bg-hold-soft" : ""}`}>
        <div>
          <h2 className="font-bold">{a.title}</h2>
          <p className="text-sm text-muted">
            {linked ? <Link className="text-route underline" to={`${home}/executions/${a.execution_id}`}>{a.workflow_name}</Link> : a.workflow_name}
            {pending ? `, asked ${ago(a.created_at)}, expires ${dateTime(a.expires_at)}` : a.decided_by && `, decided by ${a.decided_by} ${ago(a.decided_at!)}`}
          </p>
        </div>
        <Badge status={a.status} />
      </header>
      <div className="space-y-4 border-t border-line px-5 py-4">
        {a.payload.kind === "email" ? (
          <div className="text-sm">
            <p><strong>To:</strong> {a.payload.to}</p>
            <p><strong>Subject:</strong> {a.payload.subject}</p>
            <p className="mt-3 max-h-80 overflow-y-auto leading-relaxed whitespace-pre-wrap wrap-anywhere">{a.payload.body}</p>
          </div>
        ) : <div className="max-h-96 overflow-y-auto text-sm"><Markdown>{a.payload.content}</Markdown></div>}
        {a.comment && <p className="text-sm"><strong>Comment:</strong> {a.comment}</p>}
        {pending && can("MEMBER") && (
          <>
            <Input label="Comment (optional)" value={comment} maxLength={1000} onChange={(e) => setComment(e.target.value)} />
            <div className="flex gap-2">
              <Button kind="primary" busy={decide.isPending} onClick={() => decide.mutate("approve")}>{email ? "Approve and send" : "Approve"}</Button>
              <Button kind="danger" disabled={decide.isPending} onClick={() => decide.mutate("reject")}>Reject</Button>
            </div>
          </>
        )}
      </div>
    </article>
  );
}
