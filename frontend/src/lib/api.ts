export interface User {
  id: string;
  email: string;
  name: string;
  email_verified: boolean;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: unknown = null,
  ) {
    super(message);
  }
}

interface Session {
  access_token: string;
  user: User;
}

// The access token lives only in memory. The refresh token is an HttpOnly cookie that scripts,
// including injected ones, cannot read.
let accessToken: string | null = null;
let refreshing: Promise<User | null> | null = null;
let onSignedOut: () => void = () => {};

export function setSignedOutHandler(handler: () => void) {
  onSignedOut = handler;
}

async function toError(response: Response): Promise<ApiError> {
  try {
    const { error } = await response.json();
    return new ApiError(response.status, error.code, error.message, error.details);
  } catch {
    return new ApiError(response.status, "unavailable", "The server cannot be reached. Try again shortly.");
  }
}

function send(path: string, init: RequestInit): Promise<Response> {
  const headers = new Headers(init.headers);
  if (accessToken) headers.set("Authorization", `Bearer ${accessToken}`);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  return fetch(`/api/v1${path}`, { ...init, headers }).catch((error: unknown) => {
    if (init.signal?.aborted) throw error;
    throw new ApiError(0, "offline", "No connection to the server. Check your network and try again.");
  });
}

/** Restore the session from the cookie. Calls made at the same time share one request. */
export function restoreSession(): Promise<User | null> {
  refreshing ??= (async () => {
    accessToken = null;
    const response = await send("/auth/refresh", { method: "POST" });
    if (response.status === 401) return null;
    if (!response.ok) throw await toError(response);
    const session: Session = await response.json();
    accessToken = session.access_token;
    return session.user;
  })().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

export async function request(path: string, init: RequestInit = {}): Promise<Response> {
  let response = await send(path, init);
  if (response.status === 401 && accessToken) {
    if (await restoreSession()) response = await send(path, init);
    else onSignedOut();
  }
  if (!response.ok) throw await toError(response);
  return response;
}

async function json<T>(path: string, method: string, body?: unknown, headers?: HeadersInit): Promise<T> {
  const init: RequestInit = { method, headers };
  if (body !== undefined) init.body = JSON.stringify(body);
  const response = await request(path, init);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const api = {
  get: <T>(path: string) => json<T>(path, "GET"),
  post: <T = void>(path: string, body?: unknown, headers?: HeadersInit) => json<T>(path, "POST", body, headers),
  patch: <T = void>(path: string, body: unknown) => json<T>(path, "PATCH", body),
  delete: (path: string) => json<void>(path, "DELETE"),
  upload: async (path: string, file: File) => {
    const body = new FormData();
    body.append("file", file);
    await request(path, { method: "POST", body });
  },
};

export async function login(email: string, password: string): Promise<User> {
  const response = await send("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
  if (!response.ok) throw await toError(response);
  const session: Session = await response.json();
  accessToken = session.access_token;
  return session.user;
}

export async function logout(): Promise<void> {
  await send("/auth/logout", { method: "POST" });
  accessToken = null;
}

export async function download(path: string, name: string): Promise<void> {
  const url = URL.createObjectURL(await (await request(path)).blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
