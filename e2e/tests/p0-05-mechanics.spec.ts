// P0-05 journey: a player rolls through the UI and the server decides the dice; a
// physical roll is shown as a report; the GM sees both; the player cannot run any
// encounter command; a GM command is version-checked through the real stack.
import { expect, test } from "@playwright/test";
import { createInviteLink, newActor, pagePost, redeemAsNewPlayer, signIn } from "./helpers";

const GM_EMAIL = process.env.E2E_GM_EMAIL ?? "";
const GM_PASSWORD = process.env.E2E_GM_PASSWORD ?? "";

test("P0-05: server dice, labelled reports, GM-only encounters", async ({ browser }) => {
  test.setTimeout(120_000);
  expect(GM_EMAIL && GM_PASSWORD, "run via scripts/e2e.sh").toBeTruthy();

  const gm = await newActor(browser);
  await signIn(gm.page, GM_EMAIL, GM_PASSWORD);
  const created = await pagePost(gm.page, "/campaigns", { name: "Dice Campaign" });
  const campaign = (created.json as { id: string }).id;
  await gm.page.goto(`/#/campaigns/${campaign}`);
  const invite = await createInviteLink(gm.page);

  const cleo = await newActor(browser);
  await redeemAsNewPlayer(cleo.page, invite, "Cleo");
  await cleo.page.goto(`/#/campaigns/${campaign}`);
  const dice = cleo.page.getByRole("region", { name: "Dice" });
  await dice.getByLabel("Dice expression").fill("3d6+2");
  await dice.getByRole("button", { name: "Roll", exact: true }).click();
  const history = dice.getByRole("list", { name: "Roll history" });
  await expect(history.getByText(/3d6\+2 = \d+ \(rolled by the server: \d, \d, \d\)/)).toBeVisible();

  // The request carried only the expression; the stored result is the server's.
  const rolled = cleo.apiBodies.find((b) => b.includes("/rolls ") && b.includes('"kind":"server"'));
  const roll = JSON.parse(rolled!.slice(rolled!.indexOf(" ") + 1)) as {
    dice: number[];
    total: number;
  };
  expect(roll.dice).toHaveLength(3);
  expect(roll.total).toBe(roll.dice.reduce((a, b) => a + b, 0) + 2);

  await dice.getByLabel("Dice rolled (optional)").fill("1d20");
  await dice.getByLabel("Physical result").fill("17");
  await dice.getByRole("button", { name: "Report physical roll" }).click();
  await expect(history.getByText("Cleo: 1d20 = 17 (reported physical roll)")).toBeVisible();

  // The GM sees both, with the same labels.
  await gm.page.reload();
  const gmHistory = gm.page.getByRole("region", { name: "Dice" }).getByRole("list", { name: "Roll history" });
  await expect(gmHistory.getByText(/Cleo: 3d6\+2 = \d+ \(rolled by the server/)).toBeVisible();
  await expect(gmHistory.getByText("Cleo: 1d20 = 17 (reported physical roll)")).toBeVisible();

  // Encounters: GM only, version-checked.
  const encounter = await pagePost(gm.page, `/campaigns/${campaign}/encounters`, {
    name: "Ambush",
    participants: [{ name: "Goblin", hp_max: 7 }],
  });
  expect(encounter.status).toBe(201);
  const enc = encounter.json as { id: string; participants: { id: string }[] };
  const commands = `/campaigns/${campaign}/encounters/${enc.id}/commands`;
  const damage = { type: "damage", participant_id: enc.participants[0]!.id, amount: 3 };
  const byPlayer = await pagePost(cleo.page, commands, { expected_revision: 1, command: damage });
  expect(byPlayer.status).toBe(403);
  const hit = await pagePost(gm.page, commands, { expected_revision: 1, command: damage });
  expect(hit.status).toBe(200);
  expect((hit.json as { participants: { hp_current: number }[] }).participants[0]!.hp_current).toBe(4);
  const stale = await pagePost(gm.page, commands, { expected_revision: 1, command: damage });
  expect(stale.status).toBe(409);
});
