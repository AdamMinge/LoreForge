import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { App } from "./App";
import { json, mockApi } from "./test-utils";

afterEach(() => {
  vi.unstubAllGlobals();
  window.location.hash = "";
});

const me = { account: { id: "a1", display_name: "Alice" }, is_workspace_owner: false, csrf_token: "c1" };

test("anonymous visitor gets the sign-in form, then the campaign list", async () => {
  let signedIn = false;
  const calls = mockApi({
    "GET /api/v1/me": () =>
      signedIn ? json(200, me) : json(401, { error: { code: "unauthenticated", message: "x" } }),
    "POST /api/v1/auth/login": () => {
      signedIn = true;
      return json(200, { account: me.account, csrf_token: "c1" });
    },
    "GET /api/v1/campaigns": () => json(200, [{ id: "c1", name: "Campaign A", role: "player" }]),
  });
  render(<App />);
  await userEvent.type(await screen.findByLabelText("E-mail"), "alice@example.test");
  await userEvent.type(screen.getByLabelText("Password"), "synthetic-password");
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(await screen.findByRole("link", { name: "Campaign A" })).toBeInTheDocument();
  expect(screen.getByText(/Signed in as Alice/)).toBeInTheDocument();
  expect(screen.queryByRole("form", { name: "New campaign" })).not.toBeInTheDocument();
  const login = calls.find((c) => c.url === "/api/v1/auth/login");
  expect(login?.body).toEqual({ email: "alice@example.test", password: "synthetic-password" });
});

test("sign out clears the view", async () => {
  mockApi({
    "GET /api/v1/me": () => json(200, me),
    "GET /api/v1/campaigns": () => json(200, []),
    "POST /api/v1/auth/logout": () => json(204, null),
  });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
  expect(await screen.findByRole("form", { name: "Sign in" })).toBeInTheDocument();
});

test("unreachable server is reported, not shown as signed out", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("offline"))));
  render(<App />);
  expect(await screen.findByRole("alert")).toHaveTextContent(/could not be reached/);
  expect(screen.queryByRole("form", { name: "Sign in" })).not.toBeInTheDocument();
});

test("invitation link offers account creation to anonymous visitors", async () => {
  window.location.hash = "#/invite/tok123";
  const calls = mockApi({
    "GET /api/v1/me": () => json(401, { error: { code: "unauthenticated", message: "x" } }),
    "POST /api/v1/invitations/redeem": () =>
      json(201, {
        campaign: { id: "c1", name: "Campaign A", role: "player" },
        account: { id: "a9", display_name: "Dave" },
        csrf_token: "c9",
      }),
  });
  render(<App />);
  await userEvent.type(await screen.findByLabelText("E-mail"), "dave@example.test");
  await userEvent.type(screen.getByLabelText("Display name"), "Dave");
  await userEvent.type(screen.getByLabelText(/Password/), "a-long-password-1");
  await userEvent.click(screen.getByRole("button", { name: "Join campaign" }));
  const redeem = await vi.waitFor(() => {
    const call = calls.find((c) => c.url === "/api/v1/invitations/redeem");
    if (!call) throw new Error("not yet");
    return call;
  });
  expect(redeem.body).toEqual({
    token: "tok123",
    new_account: { email: "dave@example.test", password: "a-long-password-1", display_name: "Dave" },
  });
});

test("an expired session anywhere returns the app to the sign-in form", async () => {
  const calls = mockApi({
    "GET /api/v1/me": () => json(200, me),
    "GET /api/v1/campaigns": () =>
      json(401, { error: { code: "unauthenticated", message: "Authentication is required." } }),
  });
  render(<App />);
  expect(await screen.findByLabelText("E-mail")).toBeInTheDocument();
  expect(screen.queryByText(/Signed in as/)).not.toBeInTheDocument();
  expect(calls.filter((c) => c.url === "/api/v1/me")).toHaveLength(1); // no refresh loop
});
