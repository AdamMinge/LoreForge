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

/** The server could not be reached. For a change, the outcome is unknown. */
export class NetworkError extends Error {
  constructor(change: boolean) {
    super(
      change
        ? "The server could not be reached, so this change may or may not have been saved. " +
            "Reload to check before trying again."
        : "The server could not be reached. Check your connection and retry.",
    );
  }
}

/**
 * Changes without an operation key (mirrors the server's exemptions, ADR-0007): sign-in/out
 * and invitation redemption have their own single-use semantics, and preview is a read.
 * They are never retried automatically: a retry could not be recognised as the same action.
 */
const WITHOUT_OPERATION_KEY = /^\/(auth\/(login|logout)|invitations\/redeem)$|\/preview$/;

/** Automatic retries of a change whose outcome is unknown; each reuses the same Operation-Id. */
const CHANGE_RETRIES = 2;
const RETRY_DELAY_MS = 150;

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
  const change = method !== "GET";
  const idempotent = change && !WITHOUT_OPERATION_KEY.test(path);
  if (change && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  if (idempotent) {
    // One key per user action: the server applies it at most once, so an uncertain attempt
    // (connection lost before the response) is safely retried with the same key.
    headers["Operation-Id"] = options.operationId ?? crypto.randomUUID();
  }
  const init: RequestInit = {
    method,
    headers,
    body,
    credentials: "same-origin",
    cache: "no-store",
  };
  for (let attempt = 0; ; attempt += 1) {
    let response: Response | null = null;
    try {
      response = await fetch(`/api/v1${path}`, init);
    } catch {
      response = null; // the connection dropped
    }
    if (response && !fromProxyWithoutApi(response)) return response;
    if (!idempotent || attempt >= CHANGE_RETRIES) throw new NetworkError(change);
    await new Promise((resolve) => setTimeout(resolve, RETRY_DELAY_MS * (attempt + 1)));
  }
}

/**
 * The reverse proxy answered for an API that is down or restarting: 502/503/504 without
 * the API's JSON error envelope. Like a dropped connection, a change's outcome is unknown
 * (a 504 may follow a commit). The API's own 503 carries an envelope and is a real answer.
 */
function fromProxyWithoutApi(response: Response): boolean {
  const contentType = response.headers.get("content-type") ?? "";
  return [502, 503, 504].includes(response.status) && !contentType.includes("application/json");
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
