// P0-07 journey (REL-05, ADR-0002) over HTTPS through the production proxy: a GM and a
// player in two browser profiles. A response lost after commit is retried with the same
// Operation-Id (one effect); while the API is stopped, unsent text stays visible and
// labelled, and a retry after restart applies it once; after an API restart a reload shows
// committed state; a dirty editor warns before closing. Also re-measures feed latency
// through the proxy. Runs only via `scripts/e2e.sh --https`.
import { execSync } from "node:child_process";
import { expect, test, type Page } from "@playwright/test";
import { createInviteLink, newActor, pagePost, redeemAsNewPlayer, signIn } from "./helpers";

const GM_EMAIL = process.env.E2E_GM_EMAIL ?? "";
const GM_PASSWORD = process.env.E2E_GM_PASSWORD ?? "";
const COMPOSE = process.env.E2E_COMPOSE ?? "";

function compose(args: string): void {
  execSync(`${COMPOSE} ${args}`, { stdio: "pipe", timeout: 120_000 });
}

async function apiHealthy(page: Page): Promise<void> {
  await expect
    .poll(
      async () =>
        page.evaluate(async () => {
          try {
            return (await fetch("/api/v1/health")).status;
          } catch {
            return 0; // not reachable yet (or Chrome saw the host's interfaces change)
          }
        }),
      {
        timeout: 60_000,
      },
    )
    .toBe(200);
}

async function loreTitles(page: Page, campaign: string): Promise<string[]> {
  return page.evaluate(async (id) => {
    const entries = await (await fetch(`/api/v1/campaigns/${id}/lore`)).json();
    return (entries as { title: string }[]).map((e) => e.title);
  }, campaign);
}

/** Reload, tolerating Chrome's ERR_NETWORK_CHANGED: restarting a container on the same
 * host adds and removes virtual interfaces, which Chrome reports as a network change. A
 * player on another device does not see this; it is an artifact of the single-host test. */
async function reload(page: Page): Promise<void> {
  for (let attempt = 1; ; attempt += 1) {
    try {
      await page.reload();
      return;
    } catch (error) {
      if (attempt >= 3 || !String(error).includes("ERR_NETWORK_CHANGED")) throw error;
      await page.waitForTimeout(500);
    }
  }
}

const handouts = (page: Page) => page.getByRole("region", { name: "Shared handouts" });

test("P0-07: HTTPS profiles, lost responses, API restart and unsent text", async ({
  browser,
  baseURL,
}) => {
  test.skip(!COMPOSE, "needs scripts/e2e.sh --https");
  test.setTimeout(300_000);
  expect(baseURL).toMatch(/^https:\/\//);

  // --- two profiles over HTTPS ---------------------------------------------------------------
  const gm = await newActor(browser);
  await signIn(gm.page, GM_EMAIL, GM_PASSWORD);
  expect(await gm.page.evaluate(() => window.isSecureContext)).toBe(true);
  const session = (await gm.page.context().cookies()).find((c) => c.httpOnly);
  expect(session?.secure).toBe(true);
  expect(session?.sameSite).not.toBe("None");

  const created = await pagePost(gm.page, "/campaigns", { name: "Reconnect Campaign" });
  expect(created.status).toBe(201);
  const campaign = (created.json as { id: string }).id;
  await gm.page.goto(`/#/campaigns/${campaign}`);
  const invite = await createInviteLink(gm.page);
  const dora = await newActor(browser); // a second, separate browser profile
  await redeemAsNewPlayer(dora.page, invite, "Dora");
  await dora.page.goto(`/#/campaigns/${campaign}`);
  await expect(handouts(dora.page).getByText("Nothing has been shared with you yet.")).toBeVisible();

  const newLore = gm.page.getByRole("form", { name: "New lore entry" });
  const loreList = gm.page.getByRole("list", { name: "Lore entries" });

  // --- 1. the response is lost after the server committed ------------------------------------
  const keys: string[] = [];
  let dropped = false;
  await gm.page.route("**/api/v1/campaigns/*/lore", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    keys.push(route.request().headers()["operation-id"] ?? "");
    if (!dropped) {
      dropped = true;
      await route.fetch(); // the server applies it...
      return route.abort("connectionreset"); // ...but the browser never sees the answer
    }
    return route.fallback();
  });
  await newLore.getByLabel("Title").fill("Ferry Toll");
  await newLore.getByLabel("Summary").fill("Two coins per crossing");
  await newLore.getByRole("button", { name: "Add lore entry" }).click();
  await expect(newLore.getByRole("status")).toHaveText("Saved.");
  await expect(loreList.getByText("Ferry Toll (revision 1)")).toHaveCount(1);
  expect(keys).toHaveLength(2);
  expect(new Set(keys).size).toBe(1); // the automatic retry reused the Operation-Id
  expect((await loreTitles(gm.page, campaign)).filter((t) => t === "Ferry Toll")).toHaveLength(1);
  await gm.page.unroute("**/api/v1/campaigns/*/lore");

  // --- 2. the API is down: unsent text stays, labelled; retry after restart, once ------------
  compose("stop api");
  await newLore.getByLabel("Title").fill("Night Market");
  await newLore.getByRole("button", { name: "Add lore entry" }).click();
  await expect(newLore.getByRole("status")).toContainText("Not saved yet");
  await expect(newLore.getByLabel("Title")).toHaveValue("Night Market");
  await expect(handouts(dora.page).getByText(/Connection lost/)).toBeVisible();
  compose("start api");
  await apiHealthy(gm.page);
  await newLore.getByRole("button", { name: "Retry sending" }).click();
  await expect(newLore.getByRole("status")).toHaveText("Saved.");
  await expect(loreList.getByText("Night Market (revision 1)")).toHaveCount(1);
  await expect(handouts(dora.page).getByText(/Connection lost/)).toBeHidden({ timeout: 15_000 });

  // --- 3. publish, restart the API, reload: committed state comes back -----------------------
  const entries = await gm.page.evaluate(
    async (id) => (await (await fetch(`/api/v1/campaigns/${id}/lore`)).json()) as { id: string; title: string }[],
    campaign,
  );
  const ferry = entries.find((e) => e.title === "Ferry Toll")!;
  const published = await pagePost(gm.page, `/campaigns/${campaign}/publications`, {
    source_id: ferry.id,
    expected_source_revision: 1,
    fields: ["summary"],
    audience: "all_players",
    membership_ids: [],
    asset_id: null,
  });
  expect(published.status).toBe(201);
  compose("restart api");
  await apiHealthy(dora.page);
  await reload(dora.page);
  await expect(handouts(dora.page).getByText("Two coins per crossing")).toBeVisible();

  // --- 4. feed latency through the HTTPS proxy (re-measures ADR-0006) ------------------------
  const timings = await dora.page.evaluate(async (id) => {
    const values: number[] = [];
    for (let i = 0; i < 50; i += 1) {
      const start = performance.now();
      await (await fetch(`/api/v1/campaigns/${id}/feed`, { cache: "no-store" })).text();
      values.push(performance.now() - start);
    }
    return values.sort((a, b) => a - b);
  }, campaign);
  const pick = (q: number) => Math.round(timings[Math.min(timings.length - 1, Math.floor(q * timings.length))]!);
  console.log(`P0-07 LATENCY feed over HTTPS proxy n=50 median=${pick(0.5)}ms p95=${pick(0.95)}ms`);
  expect(pick(0.95)).toBeLessThan(500);

  // --- 5. a dirty editor warns before the page goes away --------------------------------------
  await newLore.getByLabel("Summary").fill("an unsent draft");
  await expect(newLore.getByRole("status")).toHaveText("Unsaved changes.");
  const dialog = new Promise<string>((resolve) =>
    gm.page.once("dialog", async (d) => {
      resolve(d.type());
      await d.accept();
    }),
  );
  await gm.page.close({ runBeforeUnload: true });
  expect(await dialog).toBe("beforeunload");
});
