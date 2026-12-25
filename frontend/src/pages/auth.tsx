import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { Button, Input, Notice } from "../components/ui";
import { api, login, type User } from "../lib/api";

function Frame({ title, children, footer }: { title: string; children: ReactNode; footer?: ReactNode }) {
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-sm flex-col justify-center px-4 py-10">
      <div className="mb-8 flex items-center gap-3"><img src="/icon.svg" alt="" className="size-9" /><span className="text-lg font-bold">Signoff</span></div>
      <h1 className="mb-5 text-2xl font-bold tracking-tight">{title}</h1>
      {children}
      {footer && <p className="mt-6 text-sm text-muted">{footer}</p>}
    </main>
  );
}

const link = "font-semibold text-route underline underline-offset-2";

/** Reads a form's fields and hands them to a mutation. */
function submit(run: (values: Record<string, string>) => void) {
  return (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    run(Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>);
  };
}

function useArrive(onSignedIn: (user: User) => void) {
  const navigate = useNavigate();
  const from = (useLocation().state as { from?: string } | null)?.from ?? "/";
  return (user: User) => {
    onSignedIn(user);
    navigate(from, { replace: true });
  };
}

export function LoginPage({ onSignedIn }: { onSignedIn: (user: User) => void }) {
  const arrive = useArrive(onSignedIn);
  const location = useLocation();
  const signIn = useMutation({ mutationFn: (v: Record<string, string>) => login(v.email!, v.password!), onSuccess: arrive });
  return (
    <Frame title="Sign in" footer={<>New here? <Link className={link} to="/register" state={location.state}>Create an account</Link></>}>
      <form className="space-y-4" onSubmit={submit(signIn.mutate)}>
        {signIn.error && <Notice tone="fail">{signIn.error.message}</Notice>}
        <Input label="Email" name="email" type="email" autoComplete="email" required />
        <Input label="Password" name="password" type="password" autoComplete="current-password" required />
        <Button type="submit" kind="primary" busy={signIn.isPending} className="w-full">Sign in</Button>
        <p className="text-sm"><Link className={link} to="/forgot-password">Forgot your password?</Link></p>
      </form>
    </Frame>
  );
}

export function RegisterPage({ onSignedIn }: { onSignedIn: (user: User) => void }) {
  const arrive = useArrive(onSignedIn);
  const location = useLocation();
  const register = useMutation({
    mutationFn: async (v: Record<string, string>) => {
      await api.post("/auth/register", v);
      return login(v.email!, v.password!);
    },
    onSuccess: arrive,
  });
  return (
    <Frame title="Create your account" footer={<>Already have one? <Link className={link} to="/login" state={location.state}>Sign in</Link></>}>
      <form className="space-y-4" onSubmit={submit(register.mutate)}>
        {register.error && <Notice tone="fail">{register.error.message}</Notice>}
        <Input label="Name" name="name" autoComplete="name" maxLength={100} required />
        <Input label="Email" name="email" type="email" autoComplete="email" required />
        <Input label="Password" name="password" type="password" autoComplete="new-password" minLength={10} hint="At least 10 characters" required />
        <Button type="submit" kind="primary" busy={register.isPending} className="w-full">Create account</Button>
      </form>
    </Frame>
  );
}

export function ForgotPage() {
  const send = useMutation({ mutationFn: (v: Record<string, string>) => api.post<{ message: string }>("/auth/forgot-password", v) });
  return (
    <Frame title="Reset your password" footer={<Link className={link} to="/login">Back to sign in</Link>}>
      {send.data ? <Notice tone="ok">{send.data.message}.</Notice> : (
        <form className="space-y-4" onSubmit={submit(send.mutate)}>
          {send.error && <Notice tone="fail">{send.error.message}</Notice>}
          <Input label="Email" name="email" type="email" autoComplete="email" required />
          <Button type="submit" kind="primary" busy={send.isPending} className="w-full">Send reset link</Button>
        </form>
      )}
    </Frame>
  );
}

const tokenFromHash = (hash: string) => new URLSearchParams(hash.slice(1)).get("token") ?? "";

export function ResetPage() {
  const token = tokenFromHash(useLocation().hash);
  const reset = useMutation({ mutationFn: (v: Record<string, string>) => api.post("/auth/reset-password", { token, password: v.password }) });
  return (
    <Frame title="Choose a new password" footer={<Link className={link} to="/login">Go to sign in</Link>}>
      {reset.isSuccess ? <Notice tone="ok">Your password is changed. You are signed out on all devices.</Notice> : (
        <form className="space-y-4" onSubmit={submit(reset.mutate)}>
          {reset.error && <Notice tone="fail">{reset.error.message}</Notice>}
          <Input label="New password" name="password" type="password" autoComplete="new-password" minLength={10} hint="At least 10 characters" required />
          <Button type="submit" kind="primary" busy={reset.isPending} className="w-full">Change password</Button>
        </form>
      )}
    </Frame>
  );
}

export function VerifyPage() {
  const token = tokenFromHash(useLocation().hash);
  const { mutate, isSuccess, error } = useMutation({ mutationFn: () => api.post("/auth/verify-email", { token }) });
  const started = useRef(false); // the link works once, and StrictMode runs effects twice
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    mutate();
  }, [mutate]);
  return (
    <Frame title="Confirm your email" footer={<Link className={link} to="/">Continue to Signoff</Link>}>
      {isSuccess ? <Notice tone="ok">Your email is confirmed.</Notice>
        : error ? <Notice tone="fail">{error.message}</Notice> : <Notice>Checking the link…</Notice>}
    </Frame>
  );
}
