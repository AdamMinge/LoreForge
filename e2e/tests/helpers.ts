import { expect, type Browser, type Page } from "@playwright/test";

export const PLAYER_PASSWORD = "synthetic-e2e-player-pw";
export const SECRET = "SECRET-E2E";

export type Actor = { page: Page; apiBodies: string[] };

/** A fresh browser context (own cookie jar) that records every /api response body. */
export async function newActor(browser: Browser): Promise<Actor> {
  const context = await browser.newContext();
  const page = await context.newPage();
  const apiBodies: string[] = [];
  page.on("response", async (response) => {
    if (!response.url().includes("/api/")) return;
    try {
      apiBodies.push(`${response.url()} ${await response.text()}`);
    } catch {
      // body unavailable (e.g. navigation); ignore
    }
  });
  return { page, apiBodies };
}

export async function signIn(page: Page, email: string, password: string): Promise<void> {
  await page.goto("/");
  await page.getByLabel("E-mail").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(/Signed in as/)).toBeVisible();
}

/** Same-origin fetch from inside the page, exactly as the app does (cookie + CSRF header). */
export async function pagePost(
  page: Page,
  path: string,
  body: unknown,
  withCsrf = true,
): Promise<{ status: number; json: unknown }> {
  return page.evaluate(
    async ([p, b, csrf]) => {
      const me = await (await fetch("/api/v1/me")).json();
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        "Operation-Id": crypto.randomUUID(),
      };
      if (csrf) headers["X-CSRF-Token"] = me.csrf_token;
      const response = await fetch(`/api/v1${p}`, {
        method: "POST",
        headers,
        body: JSON.stringify(b),
      });
      return { status: response.status, json: await response.json().catch(() => null) };
    },
    [path, body, withCsrf] as const,
  );
}

export async function createInviteLink(page: Page): Promise<string> {
  const code = page.locator("code").filter({ hasText: "#/invite/" });
  const previous = (await code.count()) > 0 ? await code.textContent() : null;
  await page.getByRole("button", { name: "Create invitation link" }).click();
  await expect(code).toBeVisible();
  if (previous) await expect(code).not.toHaveText(previous); // wait for the new link
  const url = (await code.textContent()) ?? "";
  return url.slice(url.indexOf("#/invite/"));
}

export async function redeemAsNewPlayer(page: Page, inviteHash: string, name: string) {
  await page.goto(`/${inviteHash}`);
  await page.getByLabel("E-mail").fill(`${name.toLowerCase()}@example.test`);
  await page.getByLabel("Display name").fill(name);
  await page.getByLabel(/Password/).fill(PLAYER_PASSWORD);
  await page.getByRole("button", { name: "Join campaign" }).click();
  await expect(page.getByText(`Signed in as ${name}`)).toBeVisible();
}
