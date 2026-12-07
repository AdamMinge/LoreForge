import { afterEach, vi } from "vitest";
import { json, mockApi } from "../test-utils";
import { api, ApiError, NetworkError, setCsrfToken } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
  setCsrfToken(null);
});

test("sends the CSRF token on POST but never on GET", async () => {
  const calls = mockApi({
    "GET /api/v1/me": () => json(200, {}),
    "POST /api/v1/auth/logout": () => json(204, null),
  });
  setCsrfToken("csrf-123");
  await api("/me");
  await api("/auth/logout", { method: "POST" });
  expect(calls[0]?.headers["X-CSRF-Token"]).toBeUndefined();
  expect(calls[1]?.headers["X-CSRF-Token"]).toBe("csrf-123");
});

test("uses same-origin credentials and no caching", async () => {
  const fetchMock = vi.fn(async () => json(200, {}));
  vi.stubGlobal("fetch", fetchMock);
  await api("/me");
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/v1/me",
    expect.objectContaining({ credentials: "same-origin", cache: "no-store" }),
  );
});

test("turns the error envelope into an ApiError", async () => {
  mockApi({
    "GET /api/v1/campaigns/x": () =>
      json(404, { error: { code: "not_found", message: "Nope.", request_id: "r1" } }),
  });
  const error = await api("/campaigns/x").catch((e: unknown) => e);
  expect(error).toBeInstanceOf(ApiError);
  expect(error).toMatchObject({ status: 404, code: "not_found", message: "Nope.", requestId: "r1" });
});

test("an unreachable server leaves a change's outcome unknown, and says so", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("offline"))));
  const error = await api("/campaigns", { method: "POST", body: {} }).catch((e: unknown) => e);
  expect(error).toBeInstanceOf(NetworkError);
  expect((error as Error).message).toMatch(/may or may not have been saved/);
});

test("every change carries a fresh Operation-Id unless one is given for a retry", async () => {
  const calls = mockApi({
    "GET /api/v1/me": () => json(200, {}),
    "POST /api/v1/campaigns": () => json(201, {}),
  });
  await api("/me");
  await api("/campaigns", { method: "POST", body: {} });
  await api("/campaigns", { method: "POST", body: {} });
  await api("/campaigns", { method: "POST", body: {}, operationId: "fixed-id" });
  const ids = calls.map((c) => c.headers["Operation-Id"]);
  expect(ids[0]).toBeUndefined();
  expect(ids[1]).toMatch(/^[0-9a-f-]{36}$/);
  expect(ids[2]).toMatch(/^[0-9a-f-]{36}$/);
  expect(ids[1]).not.toBe(ids[2]);
  expect(ids[3]).toBe("fixed-id");
});

test("an uncertain change is retried with the same Operation-Id", async () => {
  let attempt = 0;
  const calls = mockApi({
    "POST /api/v1/campaigns": () => {
      attempt += 1;
      if (attempt === 1) throw new TypeError("connection reset"); // outcome unknown
      return json(201, { id: "c1" });
    },
  });
  await expect(api("/campaigns", { method: "POST", body: {} })).resolves.toEqual({ id: "c1" });
  expect(calls).toHaveLength(2);
  expect(calls[0]!.headers["Operation-Id"]).toBe(calls[1]!.headers["Operation-Id"]);
});

test("reads are not retried and persistent failures still surface", async () => {
  const fetchMock = vi.fn(async () => {
    throw new TypeError("offline");
  });
  vi.stubGlobal("fetch", fetchMock);
  await expect(api("/me")).rejects.toBeInstanceOf(NetworkError);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  fetchMock.mockClear();
  await expect(api("/campaigns", { method: "POST", body: {} })).rejects.toBeInstanceOf(
    NetworkError,
  );
  expect(fetchMock).toHaveBeenCalledTimes(3); // first try + 2 retries, same key
});

test.each(["/auth/login", "/auth/logout", "/invitations/redeem", "/campaigns/c1/publications/preview"])(
  "%s has no operation key, so an unknown outcome is never retried",
  async (path) => {
    const fetchMock = vi.fn(async () => {
      throw new TypeError("connection reset");
    });
    vi.stubGlobal("fetch", fetchMock);
    await expect(api(path, { method: "POST", body: {} })).rejects.toBeInstanceOf(NetworkError);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  },
);
