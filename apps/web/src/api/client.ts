// Minimal same-origin API client. Identity lives in the HttpOnly session cookie;
// the CSRF token is kept in memory only and sent on state-changing requests.
import type { components } from "./schema";

export type Schemas = components["schemas"];

/** Dispatched on any 401 `unauthenticated`: the session ended (sign-out elsewhere, expiry). */
export const UNAUTHENTICATED_EVENT = "loreforge:unauthenticated";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | undefined;

  constructor(status: number, code: string, message: string, requestId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

/** The request may not have reached the server; nothing should be assumed saved. */
export class NetworkError extends Error {
  constructor() {
    super("The server could not be reached. Nothing was saved; check your connection and retry.");
  }
}

let csrfToken: string | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

type RequestOptions = {
  method?: "GET" | "POST" | "PATCH";
  body?: unknown;
  /** Raw (non-JSON) request body, e.g. an image file. */
  raw?: { data: Blob; contentType: string };
  headers?: Record<string, string>;
  /** Idempotency key. Pass the same value only when retrying the *same* action. */
  operationId?: string;
};

async function send(path: string, options: RequestOptions): Promise<Response> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
  let body: BodyInit | undefined;
  if (options.raw) {
    headers["Content-Type"] = options.raw.contentType;
    body = options.raw.data;
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  if (method !== "GET") {
    if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
    headers["Operation-Id"] = options.operationId ?? crypto.randomUUID();
  }
  try {
    return await fetch(`/api/v1${path}`, {
      method,
      headers,
      body,
      credentials: "same-origin",
      cache: "no-store",
    });
  } catch {
    throw new NetworkError();
  }
}

async function parse<T>(response: Response): Promise<T> {
  if (response.status === 204) return undefined as T;
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error = (data as { error?: { code?: string; message?: string; request_id?: string } })
      ?.error;
    if (response.status === 401 && error?.code === "unauthenticated") {
      window.dispatchEvent(new Event(UNAUTHENTICATED_EVENT));
    }
    throw new ApiError(
      response.status,
      error?.code ?? "http_error",
      error?.message ?? "The request failed.",
      error?.request_id,
    );
  }
  return data as T;
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  return parse<T>(await send(path, options));
}

export type Conditional<T> = { changed: false } | { changed: true; etag: string | null; data: T };

/** GET with If-None-Match: resolves to `{changed: false}` on 304 Not Modified. */
export async function getIfChanged<T>(path: string, etag: string | null): Promise<Conditional<T>> {
  const response = await send(path, { headers: etag ? { "If-None-Match": etag } : {} });
  if (response.status === 304) return { changed: false };
  const data = await parse<T>(response);
  return { changed: true, etag: response.headers.get("ETag"), data };
}
