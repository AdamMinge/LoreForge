import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { json, mockApi } from "../test-utils";
import { Dice } from "./Dice";

const CID = "11111111-1111-1111-1111-111111111111";
const ROLLS = `/api/v1/campaigns/${CID}/rolls`;

afterEach(() => vi.unstubAllGlobals());

function roll(overrides: Record<string, unknown>) {
  return {
    id: "r1",
    kind: "server",
    expression: "2d6+3",
    dice: [3, 5],
    modifier: 3,
    total: 11,
    character_id: null,
    actor_account_id: "a1",
    rules_version: "core-0.1",
    created_at: "2026-12-07T10:00:00Z",
    ...overrides,
  };
}

test("a roll sends only the expression and shows the server's dice and total", async () => {
  const calls = mockApi({
    [`GET ${ROLLS}`]: () => json(200, []),
    [`POST ${ROLLS}`]: () => json(201, roll({})),
  });
  render(<Dice campaignId={CID} />);
  const expression = await screen.findByLabelText("Dice expression");
  await userEvent.clear(expression);
  await userEvent.type(expression, "2d6+3");
  await userEvent.click(screen.getByRole("button", { name: "Roll" }));
  const history = await screen.findByRole("list", { name: "Roll history" });
  expect(await within(history).findByText(/2d6\+3 = 11/)).toBeInTheDocument();
  expect(within(history).getByText(/rolled by the server: 3, 5/)).toBeInTheDocument();
  const post = calls.find((c) => c.method === "POST")!;
  expect(post.body).toEqual({ expression: "2d6+3" }); // never a total or dice
});

test("a physical roll is sent and shown as a report, never as a server roll", async () => {
  const calls = mockApi({
    [`GET ${ROLLS}`]: () => json(200, []),
    [`POST ${ROLLS}/manual`]: () =>
      json(201, roll({ id: "r2", kind: "manual", expression: "1d20", dice: [], modifier: 0, total: 17 })),
  });
  render(<Dice campaignId={CID} />);
  await userEvent.type(await screen.findByLabelText("Physical result"), "17");
  await userEvent.click(screen.getByRole("button", { name: "Report physical roll" }));
  const history = await screen.findByRole("list", { name: "Roll history" });
  expect(await within(history).findByText(/1d20 = 17/)).toBeInTheDocument();
  expect(within(history).getByText(/reported physical roll/)).toBeInTheDocument();
  expect(within(history).queryByText(/rolled by the server/)).not.toBeInTheDocument();
  const post = calls.find((c) => c.method === "POST")!;
  expect(post.body).toEqual({ expression: "1d20", declared_total: 17 });
});

test("shows earlier rolls and the server's refusal of an invalid expression", async () => {
  mockApi({
    [`GET ${ROLLS}`]: () => json(200, [roll({}), roll({ id: "r0", kind: "manual", dice: [], total: 9 })]),
    [`POST ${ROLLS}`]: () =>
      json(422, { error: { code: "invalid_dice_expression", message: "Use a dice expression like 1d20." } }),
  });
  render(<Dice campaignId={CID} />);
  const history = await screen.findByRole("list", { name: "Roll history" });
  expect(await within(history).findAllByRole("listitem")).toHaveLength(2);
  await userEvent.click(screen.getByRole("button", { name: "Roll" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Use a dice expression like 1d20.");
});

test("a physical report needs a number before anything is sent", async () => {
  const calls = mockApi({ [`GET ${ROLLS}`]: () => json(200, []) });
  render(<Dice campaignId={CID} />);
  await userEvent.click(await screen.findByRole("button", { name: "Report physical roll" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Enter the total you rolled.");
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
});
