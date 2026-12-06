// P0-04 journey: through the real browser → proxy → API stack, a retried change with the
// same Operation-Id has exactly one effect and is marked as a replay; a stale expected
// revision is refused; history and restore work end to end.
import { expect, test, type Page } from "@playwright/test";
import { signIn } from "./helpers";

const GM_EMAIL = process.env.E2E_GM_EMAIL ?? "";
const GM_PASSWORD = process.env.E2E_GM_PASSWORD ?? "";

type Sent = { status: number; replayed: string | null; json: unknown };

/** Same-origin fetch from the page with an explicit Operation-Id (as the client's retry does). */
async function send(
  page: Page,
  method: "POST" | "PATCH",
  path: string,
  body: unknown,
  operationId: string,
): Promise<Sent> {
  return page.evaluate(
    async ([m, p, b, key]) => {
      const me = await (await fetch("/api/v1/me")).json();
      const response = await fetch(`/api/v1${p}`, {
        method: m,
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": me.csrf_token,
          "Operation-Id": key,
        },
        body: JSON.stringify(b),
      });
      return {
        status: response.status,
        replayed: response.headers.get("Operation-Replayed"),
        json: await response.json().catch(() => null),
      };
    },
    [method, path, body, operationId] as const,
  );
}

async function get(page: Page, path: string): Promise<unknown> {
  return page.evaluate(async (p) => (await fetch(`/api/v1${p}`)).json(), path);
}

test("P0-04: idempotent retries, revision conflicts, history and restore", async ({ page }) => {
  expect(GM_EMAIL && GM_PASSWORD, "run via scripts/e2e.sh").toBeTruthy();
  await signIn(page, GM_EMAIL, GM_PASSWORD);

  const campaignKey = crypto.randomUUID();
  const first = await send(page, "POST", "/campaigns", { name: "Ops Campaign" }, campaignKey);
  const retry = await send(page, "POST", "/campaigns", { name: "Ops Campaign" }, campaignKey);
  expect([first.status, retry.status]).toEqual([201, 201]);
  expect(first.replayed).toBeNull();
  expect(retry.replayed).toBe("true");
  const campaign = (first.json as { id: string }).id;
  expect((retry.json as { id: string }).id).toBe(campaign);
  const named = (await get(page, "/campaigns")) as { name: string }[];
  expect(named.filter((c) => c.name === "Ops Campaign")).toHaveLength(1);

  const reused = await send(page, "POST", "/campaigns", { name: "Different" }, campaignKey);
  expect(reused.status).toBe(409);
  expect((reused.json as { error: { code: string } }).error.code).toBe("operation_id_reused");

  const lore = `/campaigns/${campaign}/lore`;
  const entry = await send(page, "POST", lore, { title: "Mill" }, crypto.randomUUID());
  const id = (entry.json as { id: string }).id;
  const edit = await send(
    page,
    "PATCH",
    `${lore}/${id}`,
    { expected_revision: 1, title: "Wrong" },
    crypto.randomUUID(),
  );
  expect(edit.status).toBe(200);
  const stale = await send(
    page,
    "PATCH",
    `${lore}/${id}`,
    { expected_revision: 1, title: "Lost update" },
    crypto.randomUUID(),
  );
  expect(stale.status).toBe(409);
  expect((stale.json as { error: { code: string } }).error.code).toBe("revision_conflict");

  const restored = await send(
    page,
    "POST",
    `${lore}/${id}/restore`,
    { expected_revision: 2, to_revision: 1 },
    crypto.randomUUID(),
  );
  expect(restored.status).toBe(200);
  expect(restored.json).toMatchObject({ title: "Mill", revision: 3 });
  const history = (await get(page, `${lore}/${id}/revisions`)) as { kind: string }[];
  expect(history.map((r) => r.kind)).toEqual(["create", "update", "restore"]);
});
