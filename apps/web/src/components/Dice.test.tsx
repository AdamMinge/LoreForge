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
    character_name: null,
    actor_account_id: "a1",
    actor_display_name: "Alice",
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
  await userEvent.click(screen.getByRole("button", { name: /^Roll$/ }));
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
  await userEvent.type(await screen.findByLabelText("Dice rolled (optional)"), "1d20");
  await userEvent.type(screen.getByLabelText("Physical result"), "17");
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
  await userEvent.click(screen.getByRole("button", { name: /^Roll$/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Use a dice expression like 1d20.");
});

test("a physical report needs a number before anything is sent", async () => {
  const calls = mockApi({ [`GET ${ROLLS}`]: () => json(200, []) });
  render(<Dice campaignId={CID} />);
  await userEvent.click(await screen.findByRole("button", { name: "Report physical roll" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Enter the total you rolled.");
  expect(calls.filter((c) => c.method === "POST")).toHaveLength(0);
});

test("each entry names who rolled and for which character", async () => {
  mockApi({
    [`GET ${ROLLS}`]: () =>
      json(200, [
        roll({ id: "r1", character_name: "PC-Alice" }),
        roll({ id: "r2", kind: "manual", dice: [], total: 4, actor_display_name: "Bob", expression: null }),
      ]),
  });
  render(<Dice campaignId={CID} />);
  const history = await screen.findByRole("list", { name: "Roll history" });
  expect(await within(history).findByText(/Alice \(PC-Alice\): 2d6\+3 = 11/)).toBeInTheDocument();
  expect(within(history).getByText(/Bob: roll = 4 \(reported physical roll\)/)).toBeInTheDocument();
});

test("Enter in the physical result reports it and never makes a server roll", async () => {
  const calls = mockApi({
    [`GET ${ROLLS}`]: () => json(200, []),
    [`POST ${ROLLS}/manual`]: () =>
      json(201, roll({ id: "r3", kind: "manual", dice: [], total: 14, expression: null })),
  });
  render(<Dice campaignId={CID} />);
  await userEvent.type(await screen.findByLabelText("Physical result"), "14{Enter}");
  const history = await screen.findByRole("list", { name: "Roll history" });
  await within(history).findByText(/= 14 \(reported physical roll\)/);
  const posts = calls.filter((c) => c.method === "POST");
  expect(posts.map((c) => c.url)).toEqual([`${ROLLS}/manual`]);
  expect(posts[0]!.body).toEqual({ declared_total: 14 }); // no default expression attached
});

test("the newest result is announced politely to screen readers", async () => {
  mockApi({
    [`GET ${ROLLS}`]: () => json(200, []),
    [`POST ${ROLLS}`]: () => json(201, roll({})),
  });
  render(<Dice campaignId={CID} />);
  await userEvent.click(await screen.findByRole("button", { name: /^Roll$/ }));
  const status = await screen.findByRole("status");
  expect(status).toHaveAttribute("aria-live", "polite");
  expect(status).toHaveTextContent("Alice: 2d6+3 = 11 (rolled by the server: 3, 5)");
});

test("losing access to the campaign is reported to the page", async () => {
  mockApi({
    [`GET ${ROLLS}`]: () => json(404, { error: { code: "not_found", message: "Not found." } }),
  });
  const onRevoked = vi.fn();
  render(<Dice campaignId={CID} onRevoked={onRevoked} />);
  await vi.waitFor(() => expect(onRevoked).toHaveBeenCalled());
});
