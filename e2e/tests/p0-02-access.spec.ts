// P0-02 journey: GM + two players + a player of another campaign, in independent
// browser contexts against the real stack. Verifies invite single use, scoped views,
// revocation on next request, cookie flags, CSRF and absence of GM data in player traffic.
import { expect, test } from "@playwright/test";
import {
  SECRET,
  createInviteLink,
  newActor,
  pagePost,
  redeemAsNewPlayer,
  signIn,
} from "./helpers";

const GM_EMAIL = process.env.E2E_GM_EMAIL ?? "";
const GM_PASSWORD = process.env.E2E_GM_PASSWORD ?? "";

test("P0-02: invitations, scoped player views, revocation and CSRF", async ({ browser }) => {
  expect(GM_EMAIL && GM_PASSWORD, "run via scripts/e2e.sh").toBeTruthy();

  // GM signs in and prepares campaigns A (with private notes) and B.
  const gm = await newActor(browser);
  await signIn(gm.page, GM_EMAIL, GM_PASSWORD);
  const created = await pagePost(gm.page, "/campaigns", {
    name: "Campaign A",
    gm_notes: `${SECRET} campaign note`,
  });
  expect(created.status).toBe(201);
  const campaignA = (created.json as { id: string }).id;
  const pc = await pagePost(gm.page, `/campaigns/${campaignA}/characters`, {
    name: "PC-Alice",
    gm_notes: `${SECRET} character note`,
  });
  expect(pc.status).toBe(201);
  await gm.page.goto("/");
  await gm.page.getByLabel("New campaign name").fill("Campaign B");
  await gm.page.getByRole("button", { name: "Create campaign" }).click();
  await expect(gm.page.getByRole("link", { name: "Campaign B" })).toBeVisible();

  await gm.page.goto(`/#/campaigns/${campaignA}`);
  await expect(gm.page.getByText(`${SECRET} campaign note`)).toBeVisible();
  const inviteAlice = await createInviteLink(gm.page);
  const inviteBob = await createInviteLink(gm.page);
  await gm.page.goto("/");
  await gm.page.getByRole("link", { name: "Campaign B" }).click();
  const inviteCarol = await createInviteLink(gm.page);

  // Three players redeem in their own browser contexts.
  const alice = await newActor(browser);
  const bob = await newActor(browser);
  const carol = await newActor(browser);
  await redeemAsNewPlayer(alice.page, inviteAlice, "Alice");
  await expect(alice.page.getByRole("heading", { name: "Campaign A" })).toBeVisible();
  await redeemAsNewPlayer(bob.page, inviteBob, "Bob");
  await redeemAsNewPlayer(carol.page, inviteCarol, "Carol");

  // Single use: Alice's link no longer works for anyone else.
  const intruder = await newActor(browser);
  await intruder.page.goto(`/${inviteAlice}`);
  await intruder.page.getByLabel("E-mail").fill("mallory@example.test");
  await intruder.page.getByLabel("Display name").fill("Mallory");
  await intruder.page.getByLabel(/Password/).fill("synthetic-e2e-player-pw");
  await intruder.page.getByRole("button", { name: "Join campaign" }).click();
  await expect(intruder.page.getByRole("alert")).toHaveText(/invalid or has expired/);

  // GM assigns PC-Alice to Alice.
  await gm.page.goto(`/#/campaigns/${campaignA}`);
  await gm.page.reload();
  await gm.page.getByLabel("Assign PC-Alice").selectOption({ label: "Alice" });
  await expect(gm.page.getByText("PC-Alice — Alice")).toBeVisible();

  // Alice sees her character; Bob does not.
  await alice.page.reload();
  await expect(
    alice.page.getByRole("list", { name: "Your characters" }).getByText("PC-Alice"),
  ).toBeVisible();
  await bob.page.goto(`/#/campaigns/${campaignA}`);
  await bob.page.reload();
  await expect(bob.page.getByText("No character has been assigned to you yet.")).toBeVisible();

  // Carol (campaign B) cannot open campaign A: neutral not-found.
  await carol.page.goto(`/#/campaigns/${campaignA}`);
  await carol.page.reload();
  await expect(carol.page.getByRole("alert")).toHaveText("The requested resource was not found.");

  // GM revokes Bob; Bob's very next request is denied.
  await gm.page.getByRole("button", { name: "Revoke Bob" }).click();
  await expect(gm.page.getByText("Bob (revoked)")).toBeVisible();
  await bob.page.reload();
  await expect(bob.page.getByRole("alert")).toHaveText("The requested resource was not found.");
  await bob.page.goto("/");
  await expect(bob.page.getByText("No campaigns yet.")).toBeVisible();

  // CSRF: a state-changing request without the token is refused, session unaffected.
  const noToken = await pagePost(alice.page, "/auth/logout", {}, false);
  expect(noToken.status).toBe(403);
  expect((noToken.json as { error: { code: string } }).error.code).toBe("csrf_token_invalid");
  await alice.page.reload();
  await expect(alice.page.getByText("Signed in as Alice")).toBeVisible();

  // Session cookie flags as seen by the browser.
  // "__Host-lf_session" over HTTPS (Secure, no Domain, Path=/), "lf_session" on local HTTP.
  const cookie = (await alice.page.context().cookies()).find((c) =>
    ["lf_session", "__Host-lf_session"].includes(c.name),
  );
  expect(cookie?.httpOnly).toBe(true);
  expect(cookie?.sameSite).toBe("Lax");

  // No GM-private data in any player response observed by the browsers.
  for (const actor of [alice, bob, carol, intruder]) {
    expect(actor.apiBodies.length).toBeGreaterThan(0);
    for (const body of actor.apiBodies) {
      expect(body).not.toContain(SECRET);
      expect(body).not.toContain("gm_notes");
    }
  }
  // ...while the GM did receive them (the check above is meaningful).
  expect(gm.apiBodies.some((b) => b.includes(SECRET))).toBe(true);
});
