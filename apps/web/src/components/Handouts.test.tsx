import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { json, mockApi } from "../test-utils";
import { Handouts } from "./Handouts";

const CID = "11111111-1111-1111-1111-111111111111";
const FEED = `GET /api/v1/campaigns/${CID}/feed`;
const handout = {
  id: "p1",
  title: "Tavern Rumour",
  summary: "Ale is cheap",
  body: null,
  has_asset: false,
  published_at: "2026-12-07T10:00:00Z",
};

afterEach(() => vi.unstubAllGlobals());

function feedResponse(etag: string, handouts: unknown[] = [handout]): Response {
  const response = json(200, { handouts });
  response.headers.set("ETag", etag);
  return response;
}

/** Serves the given responses in order, then repeats the last one. */
function sequence(...steps: Array<() => Response>) {
  let call = 0;
  return () => steps[Math.min(call++, steps.length - 1)]!();
}

test("polls with If-None-Match and keeps the view on 304", async () => {
  const calls = mockApi({
    [FEED]: sequence(
      () => feedResponse('"e1"'),
      () => new Response(null, { status: 304, headers: { ETag: '"e1"' } }),
    ),
  });
  render(<Handouts campaignId={CID} intervalMs={5} onRevoked={() => {}} />);
  expect(await screen.findByText("Tavern Rumour")).toBeInTheDocument();
  await waitFor(() => expect(calls.length).toBeGreaterThanOrEqual(3));
  expect(calls[0]!.headers["If-None-Match"]).toBeUndefined();
  expect(calls[1]!.headers["If-None-Match"]).toBe('"e1"');
  expect(screen.getByText("Ale is cheap")).toBeInTheDocument();
  expect(screen.getByText(/Last updated/)).toBeInTheDocument();
});

test("a new feed replaces the view", async () => {
  mockApi({
    [FEED]: sequence(
      () => feedResponse('"e1"'),
      () => feedResponse('"e2"', [{ ...handout, id: "p2", title: "New Letter" }]),
    ),
  });
  render(<Handouts campaignId={CID} intervalMs={5} onRevoked={() => {}} />);
  expect(await screen.findByText("New Letter")).toBeInTheDocument();
  expect(screen.queryByText("Tavern Rumour")).not.toBeInTheDocument();
});

test("a failed poll shows a stale banner, keeps the last view and recovers", async () => {
  mockApi({
    [FEED]: sequence(
      () => feedResponse('"e1"'),
      () => {
        throw new TypeError("offline");
      },
      () => {
        throw new TypeError("offline");
      },
      () => feedResponse('"e1"'),
    ),
  });
  render(<Handouts campaignId={CID} intervalMs={5} onRevoked={() => {}} />);
  expect(await screen.findByText(/Connection lost — showing last known view/)).toBeInTheDocument();
  expect(screen.getByText("Tavern Rumour")).toBeInTheDocument();
  await waitFor(() =>
    expect(screen.queryByText(/Connection lost/)).not.toBeInTheDocument(),
  );
});

test("404 clears the view and reports revoked access", async () => {
  const onRevoked = vi.fn();
  mockApi({
    [FEED]: sequence(
      () => feedResponse('"e1"'),
      () =>
        json(404, { error: { code: "not_found", message: "The requested resource was not found.", request_id: "r" } }),
    ),
  });
  render(<Handouts campaignId={CID} intervalMs={5} onRevoked={onRevoked} />);
  await waitFor(() => expect(onRevoked).toHaveBeenCalled());
  expect(screen.queryByText("Tavern Rumour")).not.toBeInTheDocument();
});

test("handout images load only from the handout's protected asset URL", async () => {
  mockApi({ [FEED]: () => feedResponse('"e1"', [{ ...handout, has_asset: true }]) });
  render(<Handouts campaignId={CID} intervalMs={60_000} onRevoked={() => {}} />);
  const img = await screen.findByRole("img", { name: "Tavern Rumour" });
  // The URL changes with every (re)publication, so a replaced image is never shown stale.
  expect(img).toHaveAttribute(
    "src",
    `/api/v1/campaigns/${CID}/handouts/p1/asset?v=${encodeURIComponent(handout.published_at)}`,
  );
});

test("401 (signed out elsewhere or expired) clears the view and stops polling", async () => {
  const signedOut = vi.fn();
  window.addEventListener("loreforge:unauthenticated", signedOut);
  const calls = mockApi({
    [FEED]: sequence(
      () => feedResponse('"e1"'),
      () => json(401, { error: { code: "unauthenticated", message: "Sign in.", request_id: "r" } }),
    ),
  });
  render(<Handouts campaignId={CID} intervalMs={5} onRevoked={() => {}} />);
  await waitFor(() => expect(signedOut).toHaveBeenCalled());
  expect(screen.queryByText("Tavern Rumour")).not.toBeInTheDocument();
  const count = calls.length;
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(calls.length).toBe(count);
  window.removeEventListener("loreforge:unauthenticated", signedOut);
});

test("coming back online polls at once instead of waiting for the interval", async () => {
  const calls = mockApi({ [FEED]: () => feedResponse('"e1"') });
  render(<Handouts campaignId={CID} intervalMs={60_000} onRevoked={() => {}} />);
  expect(await screen.findByText("Tavern Rumour")).toBeInTheDocument();
  expect(calls).toHaveLength(1);
  window.dispatchEvent(new Event("online"));
  await waitFor(() => expect(calls).toHaveLength(2));
  window.dispatchEvent(new Event("focus"));
  await waitFor(() => expect(calls).toHaveLength(3));
});
