// P0-03 journey: GM + two players in simultaneous browsers. A targeted handout (with
// an image) reaches only its audience through polling; private source edits never
// leak; republish/unpublish propagate; revocation clears the player's view without a
// reload. Also measures publish→visible latency and the cost of a feed poll.
import { expect, test, type Page } from "@playwright/test";
import { SECRET, createInviteLink, newActor, pagePost, redeemAsNewPlayer, signIn } from "./helpers";

const GM_EMAIL = process.env.E2E_GM_EMAIL ?? "";
const GM_PASSWORD = process.env.E2E_GM_PASSWORD ?? "";
const POLL_MS = 3000;
const TARGET_MS = 5000; // 3–5 s live-refresh target (02-architecture)
// A valid 1×1 PNG.
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==",
  "base64",
);

const handouts = (page: Page) => page.getByRole("region", { name: "Shared handouts" });

function stats(values: number[]) {
  const sorted = [...values].sort((a, b) => a - b);
  const pick = (q: number) => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))]!;
  return {
    n: values.length,
    min: Math.round(sorted[0]!),
    median: Math.round(pick(0.5)),
    p95: Math.round(pick(0.95)),
    max: Math.round(sorted[sorted.length - 1]!),
  };
}

test("P0-03: targeted publication, live refresh, no leaks, revocation", async ({ browser }) => {
  test.setTimeout(240_000);
  expect(GM_EMAIL && GM_PASSWORD, "run via scripts/e2e.sh").toBeTruthy();

  // --- setup: campaign, two players in their own browsers -------------------------------
  const gm = await newActor(browser);
  await signIn(gm.page, GM_EMAIL, GM_PASSWORD);
  const created = await pagePost(gm.page, "/campaigns", { name: "Publishing Campaign" });
  expect(created.status).toBe(201);
  const campaign = (created.json as { id: string }).id;
  await gm.page.goto(`/#/campaigns/${campaign}`);
  const inviteAda = await createInviteLink(gm.page);
  const inviteBen = await createInviteLink(gm.page);
  const ada = await newActor(browser);
  const ben = await newActor(browser);
  await redeemAsNewPlayer(ada.page, inviteAda, "Ada");
  await redeemAsNewPlayer(ben.page, inviteBen, "Ben");
  for (const player of [ada, ben]) {
    await player.page.goto(`/#/campaigns/${campaign}`);
    await expect(handouts(player.page).getByText("Nothing has been shared with you yet.")).toBeVisible();
  }

  // --- GM writes private lore and uploads an image through the UI ----------------------
  await gm.page.reload();
  const newLore = gm.page.getByRole("form", { name: "New lore entry" });
  await newLore.getByLabel("Title").fill("Harbour Letter");
  await newLore.getByLabel("Summary").fill("Meet at the harbour");
  await newLore.getByLabel("Body").fill("Unshared body text");
  await newLore.getByLabel("GM secret (never published)").fill(`${SECRET} the courier is a spy`);
  await newLore.getByRole("button", { name: "Add lore entry" }).click();
  const loreList = gm.page.getByRole("list", { name: "Lore entries" });
  await expect(loreList.getByText("Harbour Letter (revision 1)")).toBeVisible();

  const upload = gm.page.getByRole("form", { name: "Upload image" });
  await upload.getByLabel("Image label").fill("Harbour map");
  await upload.getByLabel("Image file").setInputFiles({ name: "map.png", mimeType: "image/png", buffer: PNG });
  await upload.getByRole("button", { name: "Upload" }).click();
  await expect(gm.page.getByRole("list", { name: "Images" }).getByText(/Harbour map/)).toBeVisible();

  // --- preview, then publish to Ada only --------------------------------------------------
  await loreList.getByRole("button", { name: "Publish Harbour Letter" }).click();
  const publishForm = gm.page.getByRole("form", { name: "Publish Harbour Letter" });
  await publishForm.getByLabel("Include summary").check();
  await publishForm.getByLabel("Selected players").check();
  await publishForm.getByLabel("Ada").check();
  await publishForm.getByLabel("Image").selectOption({ label: "Harbour map" });
  await publishForm.getByRole("button", { name: "Preview" }).click();
  const preview = gm.page.getByRole("region", { name: "Player preview" });
  await expect(preview).toContainText("Meet at the harbour");
  await expect(preview).not.toContainText(SECRET);
  await expect(preview).not.toContainText("Unshared body text");

  const publishedAt = Date.now();
  await publishForm.getByRole("button", { name: "Publish", exact: true }).click();
  const adaHandouts = handouts(ada.page);
  await expect(adaHandouts.getByText("Meet at the harbour")).toBeVisible({ timeout: TARGET_MS });
  const firstLatency = Date.now() - publishedAt;
  const image = adaHandouts.getByRole("img", { name: "Harbour Letter" });
  await expect(image).toBeVisible();
  expect(await image.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(1);

  // Ben never sees it, even after several poll cycles.
  await ben.page.waitForTimeout(2 * POLL_MS + 1000);
  await expect(handouts(ben.page).getByText("Nothing has been shared with you yet.")).toBeVisible();

  // --- private source edits do not leak; republish does propagate ------------------------
  await loreList.getByRole("button", { name: "Edit Harbour Letter" }).click();
  const edit = gm.page.getByRole("form", { name: "Edit Harbour Letter" });
  await edit.getByLabel("Summary").fill("Meet at the north pier");
  await edit.getByLabel("GM secret (never published)").fill(`${SECRET} new secret`);
  await edit.getByRole("button", { name: "Save" }).click();
  const publications = gm.page.getByRole("list", { name: "Publications" });
  await expect(publications.getByText(/source changed since publishing/)).toBeVisible();
  await ada.page.waitForTimeout(2 * POLL_MS + 1000);
  await expect(adaHandouts.getByText("Meet at the harbour")).toBeVisible();
  await expect(adaHandouts.getByText("Meet at the north pier")).toHaveCount(0);

  // Republish goes through a fresh preview of the current source, then confirmation.
  await publications.getByRole("button", { name: "Republish Harbour Letter" }).click();
  const republishForm = gm.page.getByRole("form", { name: "Republish Harbour Letter" });
  await expect(republishForm.getByRole("button", { name: "Republish", exact: true })).toBeDisabled();
  await republishForm.getByRole("button", { name: "Preview" }).click();
  await expect(gm.page.getByRole("region", { name: "Player preview" })).toContainText(
    "Meet at the north pier",
  );
  await republishForm.getByRole("button", { name: "Republish", exact: true }).click();
  await expect(adaHandouts.getByText("Meet at the north pier")).toBeVisible({ timeout: TARGET_MS });

  await publications.getByRole("button", { name: "Unpublish Harbour Letter" }).click();
  await expect(adaHandouts.getByText("Nothing has been shared with you yet.")).toBeVisible({
    timeout: TARGET_MS,
  });

  // --- measurement: publish→visible latency (10 runs) and feed poll cost ---------------
  const latencies = [firstLatency];
  for (let i = 1; i < 10; i++) {
    const title = `Bulletin ${i}`;
    const entry = await pagePost(gm.page, `/campaigns/${campaign}/lore`, { title });
    expect(entry.status).toBe(201);
    const start = Date.now();
    const pub = await pagePost(gm.page, `/campaigns/${campaign}/publications`, {
      source_id: (entry.json as { id: string }).id,
      expected_source_revision: 1,
      audience: "all_players",
    });
    expect(pub.status).toBe(201);
    await expect(adaHandouts.getByRole("heading", { name: title })).toBeVisible({ timeout: TARGET_MS });
    latencies.push(Date.now() - start);
  }
  const pollCost = await ada.page.evaluate(async (cid) => {
    const path = `/api/v1/campaigns/${cid}/feed`;
    const etag = (await fetch(path)).headers.get("ETag") ?? "";
    const unchanged: number[] = [];
    const full: number[] = [];
    for (let i = 0; i < 50; i++) {
      let t = performance.now();
      const r = await fetch(path, { headers: { "If-None-Match": etag } });
      if (r.status !== 304) throw new Error(`expected 304, got ${r.status}`);
      unchanged.push(performance.now() - t);
      t = performance.now();
      await (await fetch(path)).text();
      full.push(performance.now() - t);
    }
    return { unchanged, full };
  }, campaign);
  const measurement = {
    poll_interval_ms: POLL_MS,
    publish_to_visible_ms: stats(latencies),
    feed_poll_304_ms: stats(pollCost.unchanged),
    feed_poll_200_ms: stats(pollCost.full),
  };
  console.log(`P0-03 MEASUREMENT ${JSON.stringify(measurement)}`);
  test.info().annotations.push({ type: "measurement", description: JSON.stringify(measurement) });
  expect(measurement.publish_to_visible_ms.max).toBeLessThanOrEqual(TARGET_MS);

  // --- revocation clears Ada's view on the next poll, without a reload -------------------
  await gm.page.reload();
  await gm.page.getByRole("list", { name: "Members" }).getByRole("button", { name: "Revoke Ada" }).click();
  await expect(ada.page.getByText("You no longer have access to this campaign.")).toBeVisible({
    timeout: TARGET_MS,
  });
  await expect(ada.page.getByText("Bulletin 1", { exact: true })).toHaveCount(0);

  // --- no leaks in any player traffic -----------------------------------------------------
  for (const [name, player] of [["Ada", ada], ["Ben", ben]] as const) {
    for (const body of player.apiBodies) {
      expect(body, `${name}: ${body.slice(0, 120)}`).not.toContain(SECRET);
      expect(body).not.toContain("Unshared body text");
      expect(body).not.toContain("gm_secret");
    }
  }
  for (const body of ben.apiBodies) {
    expect(body).not.toContain("Harbour Letter");
    expect(body).not.toContain("harbour");
  }
  expect(gm.apiBodies.some((b) => b.includes(SECRET))).toBe(true); // the GM did receive it
});
