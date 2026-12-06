import { vi } from "vitest";

export type Call = { url: string; method: string; headers: Record<string, string>; body: unknown };

export function json(status: number, body: unknown): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

/** Routes "METHOD /path" to handlers; records every call. Unknown routes fail loudly. */
export function mockApi(routes: Record<string, (body: unknown) => Response>) {
  const calls: Call[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
    calls.push({ url, method, headers: (init?.headers ?? {}) as Record<string, string>, body });
    const handler = routes[`${method} ${url}`];
    if (!handler) throw new Error(`unexpected request ${method} ${url}`);
    return handler(body);
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}
