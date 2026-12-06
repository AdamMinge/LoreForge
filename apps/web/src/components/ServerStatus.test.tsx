import { render, screen } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { ServerStatus } from "./ServerStatus";

function respond(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function stubFetch(routes: Record<string, () => Promise<Response>>) {
  const fetchMock = vi.fn((input: RequestInfo | URL, _init?: RequestInit) => {
    const handler = routes[String(input)];
    return handler ? handler() : Promise.reject(new TypeError("unexpected url"));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

test("shows checking state first", () => {
  stubFetch({ "/api/v1/health": () => new Promise(() => {}) });
  render(<ServerStatus />);
  expect(screen.getByRole("status")).toHaveTextContent("Checking server…");
});

test("shows online and ready", async () => {
  const fetchMock = stubFetch({
    "/api/v1/health": async () => respond(200, { status: "ok" }),
    "/api/v1/ready": async () =>
      respond(200, { status: "ready", checks: { database: "ok", migrations: "current" } }),
  });
  render(<ServerStatus />);
  expect(await screen.findByText("Server: online")).toBeInTheDocument();
  expect(screen.getByText("Database: ready")).toBeInTheDocument();
  // Same-origin relative URLs only; never cached.
  for (const call of fetchMock.mock.calls) {
    expect(String(call[0])).toMatch(/^\/api\/v1\//);
    expect(call[1]).toMatchObject({ cache: "no-store" });
  }
});

test("shows database not ready on 503", async () => {
  stubFetch({
    "/api/v1/health": async () => respond(200, { status: "ok" }),
    "/api/v1/ready": async () =>
      respond(503, { status: "not_ready", checks: { database: "ok", migrations: "pending" } }),
  });
  render(<ServerStatus />);
  expect(await screen.findByText("Database: not ready")).toBeInTheDocument();
  expect(screen.getByText("Server: online")).toBeInTheDocument();
});

test("shows unreachable when fetch rejects", async () => {
  stubFetch({ "/api/v1/health": () => Promise.reject(new TypeError("Failed to fetch")) });
  render(<ServerStatus />);
  expect(
    await screen.findByText("Server unreachable. Check that the Loreforge server is running."),
  ).toBeInTheDocument();
  expect(screen.queryByText("Server: online")).not.toBeInTheDocument();
});

test("treats a non-OK health response (e.g. proxy 502) as unreachable", async () => {
  stubFetch({ "/api/v1/health": async () => new Response("Bad Gateway", { status: 502 }) });
  render(<ServerStatus />);
  expect(
    await screen.findByText("Server unreachable. Check that the Loreforge server is running."),
  ).toBeInTheDocument();
});
