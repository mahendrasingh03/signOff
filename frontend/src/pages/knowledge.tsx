import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { Async, Button, Empty, Input, PageHeader, Pager, Panel, useFeedback } from "../components/ui";
import { api } from "../lib/api";
import { ago, plural } from "../lib/format";
import type { Page } from "../lib/types";
import { useWorkspace } from "../lib/workspace";

interface Doc { id: string; name: string; status: "PROCESSING" | "READY" | "FAILED"; error: string | null; chunk_count: number; created_at: string }
interface Hit { document_name: string; page: number | null; content: string; score: number }
interface Memory { id: string; kind: "fact" | "run"; content: string; created_at: string }

export function KnowledgePage() {
  const { base, can } = useWorkspace();
  const queries = useQueryClient();
  const { toast, confirm } = useFeedback();
  const picker = useRef<HTMLInputElement>(null);
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState("");
  const [fact, setFact] = useState("");
  const fail = (e: Error) => toast(e.message, "fail");
  const reload = (what: string) => void queries.invalidateQueries({ queryKey: [base, what] });

  const documents = useQuery({
    queryKey: [base, "documents", offset],
    queryFn: () => api.get<Page<Doc>>(`${base}/knowledge/documents?offset=${offset}`),
    refetchInterval: (q) => (q.state.data?.items.some((d) => d.status === "PROCESSING") ? 1500 : false),
  });
  const memories = useQuery({ queryKey: [base, "memories"], queryFn: () => api.get<Page<Memory>>(`${base}/knowledge/memories?limit=50`) });
  const upload = useMutation({
    mutationFn: async (files: File[]) => { for (const f of files) await api.upload(`${base}/knowledge/upload`, f); },
    onError: fail, onSettled: () => reload("documents"),
  });
  const removeDocument = useMutation({ mutationFn: (id: string) => api.delete(`${base}/knowledge/documents/${id}`), onSuccess: () => { reload("documents"); toast("Document deleted"); }, onError: fail });
  const search = useMutation({ mutationFn: () => api.post<Hit[]>(`${base}/knowledge/search`, { query }), onError: fail });
  const addFact = useMutation({ mutationFn: () => api.post(`${base}/knowledge/memories`, { content: fact }), onSuccess: () => { setFact(""); reload("memories"); }, onError: fail });
  const forget = useMutation({ mutationFn: (id: string) => api.delete(`${base}/knowledge/memories/${id}`), onSuccess: () => reload("memories"), onError: fail });

  return (
    <>
      <PageHeader title="Knowledge" actions={can("MEMBER") && (
        <>
          <input ref={picker} type="file" accept=".pdf,.docx,.txt" multiple hidden aria-label="Documents to upload"
            onChange={(e) => { upload.mutate([...(e.target.files ?? [])]); e.target.value = ""; }} />
          <Button kind="primary" busy={upload.isPending} onClick={() => picker.current?.click()}>{upload.isPending ? "Uploading…" : "Upload documents"}</Button>
        </>)}>
        Agents search these documents and cite them by name and page. PDF, DOCX and TXT, up to 10 MB each.
      </PageHeader>
      <div className="grid items-start gap-6 lg:grid-cols-2">
        <Panel title="Documents" flush>
          <Async query={documents}>{(page) => page.items.length === 0
            ? <Empty title="No documents yet">Upload a handbook, contract or notes, then ask for research on them.</Empty>
            : <>
                <ul>{page.items.map((d) => (
                  <li key={d.id} className="flex items-center justify-between gap-3 border-b border-line px-5 py-3 last:border-0">
                    <div className="min-w-0"><p className="truncate font-semibold">{d.name}</p>
                      <p className={`text-sm ${d.status === "FAILED" ? "text-fail" : "text-muted"}`}>
                        {d.status === "READY" ? `Ready, ${plural(d.chunk_count, "passage")}` : d.status === "FAILED" ? d.error : "Reading the document…"}</p></div>
                    {can("MEMBER") && <Button kind="danger" onClick={() => void confirm({ title: `Delete “${d.name}”?`, body: "Agents can no longer use it. Finished reports stay as they are.", action: "Delete document" })
                      .then((yes) => yes && removeDocument.mutate(d.id))}>Delete</Button>}
                  </li>
                ))}</ul>
                <Pager {...page} onChange={setOffset} />
              </>}
          </Async>
        </Panel>
        <Panel title="Try a search">
          <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); search.mutate(); }}>
            <div className="grow"><Input label="Question or keywords" value={query} minLength={2} maxLength={300} required onChange={(e) => setQuery(e.target.value)} /></div>
            <Button type="submit" busy={search.isPending}>Search</Button>
          </form>
          {search.data && (search.data.length === 0
            ? <p className="mt-4 text-sm text-muted">No passage matches. Try words that appear in the document.</p>
            : <ul className="mt-4 space-y-4 text-sm">{search.data.map((h, i) => (
                <li key={i}><p className="font-semibold">{h.document_name}{h.page && `, page ${h.page}`} <span className="font-normal text-muted">{Math.round(h.score * 100)}% match</span></p>
                  <p className="line-clamp-4 leading-relaxed wrap-anywhere">{h.content}</p></li>
              ))}</ul>)}
        </Panel>
        <div className="lg:col-span-2">
          <Panel title="Memory" flush>
            <div className="border-b border-line px-5 py-4">
              <p className="mb-3 max-w-[70ch] text-sm text-muted">Notes that agents recall when a new task is related. Finished, approved runs add their conclusions by themselves.</p>
              {can("MEMBER") && (
                <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); addFact.mutate(); }}>
                  <div className="grow"><Input label="Something agents should know" value={fact} minLength={3} maxLength={1000} required placeholder="Our reports always use euros" onChange={(e) => setFact(e.target.value)} /></div>
                  <Button type="submit" busy={addFact.isPending}>Add note</Button>
                </form>
              )}
            </div>
            <Async query={memories}>{(page) => page.items.length === 0
              ? <Empty title="Nothing remembered yet">Add a note, or let a finished run add the first one.</Empty>
              : <ul>{page.items.map((m) => (
                  <li key={m.id} className="flex items-start justify-between gap-3 border-b border-line px-5 py-3 last:border-0">
                    <div className="min-w-0 text-sm"><p className="line-clamp-3 whitespace-pre-line wrap-anywhere">{m.content}</p>
                      <p className="mt-1 text-muted">{m.kind === "fact" ? "Added by a person" : "From a finished run"}, {ago(m.created_at)}</p></div>
                    {can("MEMBER") && <Button onClick={() => forget.mutate(m.id)}>Forget</Button>}
                  </li>
                ))}</ul>}
            </Async>
          </Panel>
        </div>
      </div>
    </>
  );
}
