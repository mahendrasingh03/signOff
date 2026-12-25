import {
  createContext, useCallback, useContext, useEffect, useId, useRef, useState,
  type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from "react";
import type { Approval, Status, Task } from "../lib/types";

const cx = (...parts: (string | false | undefined)[]) => parts.filter(Boolean).join(" ");

const BUTTONS = {
  primary: "bg-route text-white hover:bg-[#174fa5]",
  plain: "bg-panel text-ink border border-line hover:border-muted",
  quiet: "text-route hover:bg-route-soft",
  danger: "bg-panel text-fail border border-line hover:border-fail",
};

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  kind?: keyof typeof BUTTONS;
  busy?: boolean;
}

export function Button({ kind = "plain", busy, className, disabled, type = "button", ...rest }: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled || busy}
      aria-busy={busy}
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-md px-3.5 py-2 text-sm font-semibold whitespace-nowrap",
        "disabled:opacity-50",
        BUTTONS[kind],
        className,
      )}
      {...rest}
    />
  );
}

const CONTROL = "w-full rounded-md border border-[#9fb0c6] bg-panel px-3 py-2 text-sm placeholder:text-muted disabled:bg-paper";

function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-sm font-semibold">{label}</label>
      {children(id)}
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  );
}

interface Labelled {
  label: string;
  hint?: ReactNode;
}

export function Input({ label, hint, ...rest }: Labelled & InputHTMLAttributes<HTMLInputElement>) {
  return <Field label={label} hint={hint}>{(id) => <input id={id} className={CONTROL} {...rest} />}</Field>;
}

export function TextArea({ label, hint, ...rest }: Labelled & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <Field label={label} hint={hint}>{(id) => <textarea id={id} rows={4} className={CONTROL} {...rest} />}</Field>;
}

export function Select({ label, hint, ...rest }: Labelled & SelectHTMLAttributes<HTMLSelectElement>) {
  return <Field label={label} hint={hint}>{(id) => <select id={id} className={CONTROL} {...rest} />}</Field>;
}

export function Checkbox({ label, ...rest }: { label: string } & InputHTMLAttributes<HTMLInputElement>) {
  return (
    <label className="flex items-center gap-2 py-0.5 text-sm">
      <input type="checkbox" className="size-4 accent-route" {...rest} />
      {label}
    </label>
  );
}

export function PageHeader({ title, children, actions }: { title: string; children?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-2xl font-bold tracking-tight wrap-anywhere">{title}</h1>
        {children && <div className="mt-1 max-w-[70ch] text-sm text-muted">{children}</div>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </header>
  );
}

export function Panel({ title, actions, children, flush }: {
  title?: string; actions?: ReactNode; children: ReactNode; flush?: boolean;
}) {
  return (
    <section className="rounded-md border border-line bg-panel">
      {title && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3">
          <h2 className="font-bold">{title}</h2>
          {actions}
        </div>
      )}
      <div className={flush ? "" : "p-5"}>{children}</div>
    </section>
  );
}

const TONES = {
  neutral: "bg-paper text-muted",
  active: "bg-route-soft text-[#174fa5]",
  hold: "bg-hold-soft text-hold-ink",
  ok: "bg-ok-soft text-ok",
  fail: "bg-fail-soft text-fail",
};

const STATES: Record<Status | Task["status"] | Approval["status"], [keyof typeof TONES, string]> = {
  PENDING: ["hold", "Needs a decision"],
  QUEUED: ["neutral", "Queued"],
  RUNNING: ["active", "Running"],
  WAITING_FOR_APPROVAL: ["hold", "Needs a decision"],
  WAITING: ["hold", "Needs a decision"],
  PAUSED: ["neutral", "Paused"],
  COMPLETED: ["ok", "Completed"],
  FAILED: ["fail", "Failed"],
  CANCELLED: ["neutral", "Cancelled"],
  SKIPPED: ["neutral", "Skipped"],
  APPROVED: ["ok", "Approved"],
  REJECTED: ["fail", "Rejected"],
  EXPIRED: ["neutral", "Expired"],
};

export function Badge({ status }: { status: keyof typeof STATES }) {
  const [tone, label] = STATES[status];
  return <span className={cx("inline-block rounded px-2 py-0.5 text-xs font-semibold whitespace-nowrap", TONES[tone])}>{label}</span>;
}

export function Notice({ tone = "neutral", children, actions }: {
  tone?: keyof typeof TONES; children: ReactNode; actions?: ReactNode;
}) {
  return (
    <div role={tone === "fail" ? "alert" : undefined}
      className={cx("flex flex-wrap items-center justify-between gap-3 rounded-md px-4 py-3 text-sm", TONES[tone])}>
      <div className="min-w-0 wrap-anywhere">{children}</div>
      {actions}
    </div>
  );
}

export function Empty({ title, children, action }: { title: string; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="px-5 py-12 text-center">
      <p className="font-semibold">{title}</p>
      <p className="mx-auto mt-1 max-w-[52ch] text-sm text-muted">{children}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Loading() {
  return <p role="status" className="working px-5 py-12 text-center text-sm text-muted">Loading…</p>;
}

/** Shows the loading or error state of a query, or its data. */
export function Async<T>({ query, children }: {
  query: { data: T | undefined; error: Error | null; refetch: () => unknown };
  children: (data: T) => ReactNode;
}) {
  if (query.data !== undefined) return <>{children(query.data)}</>;
  if (!query.error) return <Loading />;
  return <Notice tone="fail" actions={<Button onClick={() => query.refetch()}>Try again</Button>}>{query.error.message}</Notice>;
}

export function Pager({ offset, limit, total, onChange }: {
  offset: number; limit: number; total: number; onChange: (offset: number) => void;
}) {
  if (total <= limit) return null;
  return (
    <div className="flex items-center justify-between border-t border-line px-5 py-3 text-sm text-muted">
      <span>{offset + 1}–{Math.min(offset + limit, total)} of {total}</span>
      <div className="flex gap-2">
        <Button disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>Newer</Button>
        <Button disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Older</Button>
      </div>
    </div>
  );
}

// --- Toasts and confirmation, available everywhere through one hook ---------------------------

interface Confirmation {
  title: string;
  body: string;
  action: string;
}

interface Feedback {
  toast: (message: string, tone?: "ok" | "fail") => void;
  confirm: (options: Confirmation) => Promise<boolean>;
}

const FeedbackContext = createContext<Feedback | null>(null);

export function useFeedback(): Feedback {
  const value = useContext(FeedbackContext);
  if (!value) throw new Error("useFeedback needs a FeedbackProvider above it");
  return value;
}

export function FeedbackProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<{ id: number; message: string; tone: "ok" | "fail" }[]>([]);
  const [asking, setAsking] = useState<Confirmation | null>(null);
  const answer = useRef<(value: boolean) => void>(() => {});
  const dialog = useRef<HTMLDialogElement>(null);
  const nextId = useRef(0);

  const toast = useCallback((message: string, tone: "ok" | "fail" = "ok") => {
    const id = nextId.current++;
    setToasts((all) => [...all, { id, message, tone }]);
    setTimeout(() => setToasts((all) => all.filter((t) => t.id !== id)), tone === "fail" ? 9000 : 4000);
  }, []);

  const confirm = useCallback((options: Confirmation) => {
    setAsking(options);
    return new Promise<boolean>((resolve) => {
      answer.current = resolve;
    });
  }, []);

  useEffect(() => {
    if (asking) dialog.current?.showModal();
  }, [asking]);

  const close = (value: boolean) => {
    dialog.current?.close();
    setAsking(null);
    answer.current(value);
  };

  const [value] = useState<Feedback>({ toast, confirm });
  return (
    <FeedbackContext.Provider value={value}>
      {children}
      <div aria-live="polite" className="fixed right-4 bottom-4 z-50 flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2">
        {toasts.map((t) => (
          <div key={t.id} className={cx("rounded-md px-4 py-3 text-sm font-medium text-white shadow-lg", t.tone === "ok" ? "bg-ink" : "bg-fail")}>
            {t.message}
          </div>
        ))}
      </div>
      <dialog ref={dialog} onCancel={(e) => { e.preventDefault(); close(false); }}
        className="m-auto w-[min(26rem,calc(100vw-2rem))] rounded-md p-6 text-ink backdrop:bg-ink/40">
        {asking && (
          <>
            <h2 className="text-lg font-bold">{asking.title}</h2>
            <p className="mt-2 text-sm text-muted">{asking.body}</p>
            <div className="mt-6 flex justify-end gap-2">
              <Button autoFocus onClick={() => close(false)}>Keep</Button>
              <Button kind="danger" onClick={() => close(true)}>{asking.action}</Button>
            </div>
          </>
        )}
      </dialog>
    </FeedbackContext.Provider>
  );
}
