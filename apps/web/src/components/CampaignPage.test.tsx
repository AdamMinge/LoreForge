import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { json, mockApi } from "../test-utils";
import { CampaignPage } from "./CampaignPage";

const CID = "11111111-1111-1111-1111-111111111111";

afterEach(() => vi.unstubAllGlobals());

const gmPublishingRoutes = {
  [`GET /api/v1/campaigns/${CID}/lore`]: () => json(200, []),
  [`GET /api/v1/campaigns/${CID}/publications`]: () => json(200, []),
  [`GET /api/v1/campaigns/${CID}/assets`]: () => json(200, []),
  [`GET /api/v1/campaigns/${CID}/rolls`]: () => json(200, []),
};

test("player view is cleared when the feed reports lost access", async () => {
  mockApi({
    [`GET /api/v1/campaigns/${CID}`]: () => json(200, { role: "player", id: CID, name: "Campaign A" }),
    [`GET /api/v1/campaigns/${CID}/characters`]: () => json(200, [{ id: "pc1", name: "PC-Alice" }]),
    [`GET /api/v1/campaigns/${CID}/rolls`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/feed`]: () =>
      json(404, { error: { code: "not_found", message: "The requested resource was not found.", request_id: "r" } }),
  });
  render(<CampaignPage campaignId={CID} />);
  expect(await screen.findByText("You no longer have access to this campaign.")).toBeInTheDocument();
  expect(screen.queryByText("PC-Alice")).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Campaign A" })).not.toBeInTheDocument();
});

test("player view shows only the projection and never calls GM endpoints", async () => {
  const calls = mockApi({
    [`GET /api/v1/campaigns/${CID}`]: () => json(200, { role: "player", id: CID, name: "Campaign A" }),
    [`GET /api/v1/campaigns/${CID}/characters`]: () => json(200, [{ id: "pc1", name: "PC-Alice" }]),
    [`GET /api/v1/campaigns/${CID}/rolls`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/feed`]: () => json(200, { handouts: [] }),
  });
  render(<CampaignPage campaignId={CID} />);
  expect(await screen.findByText("PC-Alice")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Campaign A" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /invitation/i })).not.toBeInTheDocument();
  expect(screen.queryByText(/GM notes/i)).not.toBeInTheDocument();
  expect(await screen.findByText(/Nothing has been shared/)).toBeInTheDocument();
  const gmOnly = ["/members", "/lore", "/publications", "/assets", "/invitations"];
  expect(calls.some((c) => gmOnly.some((path) => c.url.includes(path)))).toBe(false);
});

test("GM view lists members and can revoke one", async () => {
  const member = { membership_id: "m1", account_id: "a1", display_name: "Alice", status: "active" };
  const calls = mockApi({
    [`GET /api/v1/campaigns/${CID}`]: () =>
      json(200, { role: "gm", id: CID, name: "Campaign A", gm_notes: "private", revision: 1 }),
    [`GET /api/v1/campaigns/${CID}/members`]: () => json(200, [member]),
    [`GET /api/v1/campaigns/${CID}/characters`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/invitations`]: () => json(200, []),
    ...gmPublishingRoutes,
    [`POST /api/v1/campaigns/${CID}/members/m1/revoke`]: () => json(200, { ...member, status: "revoked" }),
  });
  render(<CampaignPage campaignId={CID} />);
  const members = await screen.findByRole("list", { name: "Members" });
  expect(await within(members).findByText(/Alice/)).toBeInTheDocument();
  expect(screen.getByText("private")).toBeInTheDocument();
  await userEvent.click(within(members).getByRole("button", { name: "Revoke Alice" }));
  expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/members/m1/revoke"))).toBe(true);
});

test("GM can create an invitation link that is shown once", async () => {
  mockApi({
    [`GET /api/v1/campaigns/${CID}`]: () =>
      json(200, { role: "gm", id: CID, name: "Campaign A", gm_notes: "", revision: 1 }),
    [`GET /api/v1/campaigns/${CID}/members`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/characters`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/invitations`]: () => json(200, []),
    ...gmPublishingRoutes,
    [`POST /api/v1/campaigns/${CID}/invitations`]: () =>
      json(201, { id: "i1", campaign_id: CID, token: "tok123", expires_at: "2030-01-01T00:00:00Z" }),
  });
  render(<CampaignPage campaignId={CID} />);
  await userEvent.click(await screen.findByRole("button", { name: "Create invitation link" }));
  expect(await screen.findByText(/#\/invite\/tok123/)).toBeInTheDocument();
});

test("a replayed invitation never shows a broken link", async () => {
  mockApi({
    [`GET /api/v1/campaigns/${CID}`]: () =>
      json(200, { role: "gm", id: CID, name: "Campaign A", gm_notes: "", revision: 1 }),
    [`GET /api/v1/campaigns/${CID}/members`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/characters`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/invitations`]: () => json(200, []),
    ...gmPublishingRoutes,
    // A retried request whose first attempt already committed: the secret is not replayed.
    [`POST /api/v1/campaigns/${CID}/invitations`]: () =>
      json(201, { id: "i1", campaign_id: CID, token: null, expires_at: "2030-01-01T00:00:00Z" }),
  });
  render(<CampaignPage campaignId={CID} />);
  await userEvent.click(await screen.findByRole("button", { name: "Create invitation link" }));
  expect(await screen.findByText(/link can no longer be shown/)).toBeInTheDocument();
  expect(screen.queryByText(/invite\/null/)).not.toBeInTheDocument();
});

const gmCampaign = { role: "gm", id: CID, name: "Campaign A", gm_notes: "", revision: 1 };

test("GM can reinstate a revoked member", async () => {
  const member = { membership_id: "m1", account_id: "a1", display_name: "Alice", status: "revoked" };
  const calls = mockApi({
    [`GET /api/v1/campaigns/${CID}`]: () => json(200, gmCampaign),
    [`GET /api/v1/campaigns/${CID}/members`]: () => json(200, [member]),
    [`GET /api/v1/campaigns/${CID}/characters`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/invitations`]: () => json(200, []),
    ...gmPublishingRoutes,
    [`POST /api/v1/campaigns/${CID}/members/m1/reinstate`]: () =>
      json(200, { ...member, status: "active" }),
  });
  render(<CampaignPage campaignId={CID} />);
  const members = await screen.findByRole("list", { name: "Members" });
  await userEvent.click(await within(members).findByRole("button", { name: "Reinstate Alice" }));
  expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/members/m1/reinstate"))).toBe(true);
});

test("GM sees invitation statuses and can revoke only pending ones", async () => {
  const pending = { id: "i1", created_at: "2026-12-01T10:00:00Z", expires_at: "2030-01-01T00:00:00Z", status: "pending" };
  const used = { ...pending, id: "i2", status: "redeemed" };
  const calls = mockApi({
    [`GET /api/v1/campaigns/${CID}`]: () => json(200, gmCampaign),
    [`GET /api/v1/campaigns/${CID}/members`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/characters`]: () => json(200, []),
    [`GET /api/v1/campaigns/${CID}/invitations`]: () => json(200, [pending, used]),
    ...gmPublishingRoutes,
    [`POST /api/v1/campaigns/${CID}/invitations/i1/revoke`]: () =>
      json(200, { ...pending, status: "revoked" }),
  });
  render(<CampaignPage campaignId={CID} />);
  const list = await screen.findByRole("list", { name: "Invitations" });
  expect(await within(list).findByText(/redeemed/)).toBeInTheDocument();
  const buttons = within(list).getAllByRole("button", { name: /Revoke invitation/ });
  expect(buttons).toHaveLength(1);
  await userEvent.click(buttons[0]!);
  expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/invitations/i1/revoke"))).toBe(true);
});

test("inaccessible campaign shows a neutral not-found message", async () => {
  mockApi({
    [`GET /api/v1/campaigns/${CID}`]: () =>
      json(404, { error: { code: "not_found", message: "The requested resource was not found.", request_id: "r" } }),
  });
  render(<CampaignPage campaignId={CID} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("The requested resource was not found.");
});
