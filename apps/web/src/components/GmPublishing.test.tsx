import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { json, mockApi } from "../test-utils";
import { GmPublishing } from "./GmPublishing";

const CID = "11111111-1111-1111-1111-111111111111";
const BASE = `/api/v1/campaigns/${CID}`;
const entry = {
  id: "e1",
  title: "Old Mill",
  summary: "A ruined mill",
  body: "Avoid at night",
  gm_secret: "SECRET vampire",
  revision: 2,
  updated_at: "2026-12-07T10:00:00Z",
};
const members = [
  {
    membership_id: "m1",
    account_id: "a1",
    display_name: "Alice",
    status: "active" as const,
  },
  {
    membership_id: "m2",
    account_id: "a2",
    display_name: "Bob",
    status: "active" as const,
  },
];
const publication = {
  id: "p1",
  source_id: "e1",
  source_title: "Old Mill",
  source_revision: 1,
  stale: true,
  status: "published",
  audience: "selected",
  membership_ids: ["m1"],
  fields: ["summary"],
  asset_id: null,
  revision: 3,
  published_at: "2026-12-07T09:00:00Z",
  player_view: {
    title: "Old Mill",
    summary: "old summary",
    body: null,
    has_asset: false,
  },
};

afterEach(() => vi.unstubAllGlobals());

function routes(extra: Record<string, (body: unknown) => Response> = {}) {
  return mockApi({
    [`GET ${BASE}/lore`]: () => json(200, [entry]),
    [`GET ${BASE}/publications`]: () => json(200, [publication]),
    [`GET ${BASE}/assets`]: () => json(200, []),
    ...extra,
  });
}

test("preview shows the server's exact player view, never the GM secret", async () => {
  const calls = routes({
    [`POST ${BASE}/publications/preview`]: () =>
      json(200, {
        source_revision: 2,
        player_view: {
          title: "Old Mill",
          summary: "A ruined mill",
          body: null,
          has_asset: false,
        },
      }),
    [`POST ${BASE}/publications`]: () => json(201, publication),
  });
  render(<GmPublishing campaignId={CID} members={members} />);
  const lore = await screen.findByRole("list", { name: "Lore entries" });
  await userEvent.click(
    within(lore).getByRole("button", { name: "Publish Old Mill" }),
  );
  const form = screen.getByRole("form", { name: "Publish Old Mill" });
  await userEvent.click(within(form).getByLabelText("Include summary"));
  await userEvent.click(within(form).getByLabelText("Selected players"));
  await userEvent.click(within(form).getByLabelText("Alice"));
  expect(within(form).getByRole("button", { name: "Publish" })).toBeDisabled(); // preview first
  await userEvent.click(within(form).getByRole("button", { name: "Preview" }));

  const preview = await screen.findByRole("region", { name: "Player preview" });
  expect(preview).toHaveTextContent("A ruined mill");
  expect(preview).not.toHaveTextContent("SECRET");
  const sent = calls.find((c) => c.url.endsWith("/publications/preview"))!.body;
  expect(sent).toEqual({
    source_id: "e1",
    expected_source_revision: 2,
    fields: ["summary"],
    audience: "selected",
    membership_ids: ["m1"],
    asset_id: null,
  });

  await userEvent.click(within(form).getByRole("button", { name: "Publish" }));
  const publish = calls.find(
    (c) => c.method === "POST" && c.url === `${BASE}/publications`,
  );
  expect(publish?.body).toEqual(sent);
});

test("republish goes through a fresh preview of the current source", async () => {
  const calls = routes({
    [`POST ${BASE}/publications/preview`]: () =>
      json(200, {
        source_revision: 2,
        player_view: {
          title: "Old Mill",
          summary: "A ruined mill",
          body: null,
          has_asset: false,
        },
      }),
    [`POST ${BASE}/publications/p1/republish`]: () =>
      json(200, { ...publication, stale: false, revision: 4 }),
  });
  render(<GmPublishing campaignId={CID} members={members} />);
  const list = await screen.findByRole("list", { name: "Publications" });
  await userEvent.click(
    within(list).getByRole("button", { name: "Republish Old Mill" }),
  );
  const form = screen.getByRole("form", { name: "Republish Old Mill" });
  expect(within(form).getByLabelText("Include summary")).toBeChecked(); // prefilled
  expect(within(form).getByLabelText("Alice")).toBeChecked();
  const confirm = within(form).getByRole("button", { name: "Republish" });
  expect(confirm).toBeDisabled();
  await userEvent.click(within(form).getByRole("button", { name: "Preview" }));
  expect(
    await screen.findByRole("region", { name: "Player preview" }),
  ).toHaveTextContent("A ruined mill");
  await userEvent.click(confirm);
  expect(calls.find((c) => c.url.endsWith("/p1/republish"))?.body).toEqual({
    expected_revision: 3,
    expected_source_revision: 2,
    fields: ["summary"],
    audience: "selected",
    membership_ids: ["m1"],
    asset_id: null,
  });
});

test("stale publications are flagged and can be unpublished", async () => {
  const calls = routes({
    [`POST ${BASE}/publications/p1/unpublish`]: () =>
      json(200, { ...publication, status: "unpublished", revision: 4 }),
  });
  render(<GmPublishing campaignId={CID} members={members} />);
  const list = await screen.findByRole("list", { name: "Publications" });
  expect(
    within(list).getByText(/source changed since publishing/i),
  ).toBeInTheDocument();
  expect(within(list).getByText(/Alice/)).toBeInTheDocument();

  await userEvent.click(
    within(list).getByRole("button", { name: "Unpublish Old Mill" }),
  );
  expect(calls.find((c) => c.url.endsWith("/p1/unpublish"))?.body).toEqual({
    expected_revision: 3,
  });
});

test("GM can create and edit lore with the expected revision", async () => {
  const calls = routes({
    [`POST ${BASE}/lore`]: () =>
      json(201, { ...entry, id: "e2", title: "River" }),
    [`PATCH ${BASE}/lore/e1`]: () => json(200, { ...entry, revision: 3 }),
  });
  render(<GmPublishing campaignId={CID} members={members} />);
  const create = await screen.findByRole("form", { name: "New lore entry" });
  await userEvent.type(within(create).getByLabelText("Title"), "River");
  await userEvent.type(
    within(create).getByLabelText("GM secret (never published)"),
    "hidden",
  );
  await userEvent.click(
    within(create).getByRole("button", { name: "Add lore entry" }),
  );
  expect(
    calls.find((c) => c.method === "POST" && c.url === `${BASE}/lore`)?.body,
  ).toMatchObject({
    title: "River",
    gm_secret: "hidden",
  });

  const lore = screen.getByRole("list", { name: "Lore entries" });
  await userEvent.click(
    within(lore).getByRole("button", { name: "Edit Old Mill" }),
  );
  const edit = screen.getByRole("form", { name: "Edit Old Mill" });
  const summary = within(edit).getByLabelText("Summary");
  await userEvent.clear(summary);
  await userEvent.type(summary, "New summary");
  await userEvent.click(within(edit).getByRole("button", { name: "Save" }));
  expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({
    expected_revision: 2,
    summary: "New summary",
  });
});

test("image upload sends the raw file with its type", async () => {
  const calls = routes({
    [`POST ${BASE}/assets?label=Map`]: () =>
      json(201, {
        id: "as1",
        label: "Map",
        media_type: "image/png",
        byte_size: 10,
        width: 1,
        height: 1,
        created_at: "2026-12-07T10:00:00Z",
      }),
  });
  render(<GmPublishing campaignId={CID} members={members} />);
  const form = await screen.findByRole("form", { name: "Upload image" });
  await userEvent.type(within(form).getByLabelText("Image label"), "Map");
  const file = new File([new Uint8Array([137, 80, 78, 71])], "map.png", {
    type: "image/png",
  });
  await userEvent.upload(within(form).getByLabelText("Image file"), file);
  await userEvent.click(within(form).getByRole("button", { name: "Upload" }));
  const upload = calls.find((c) => c.url.includes("/assets?label="));
  expect(upload?.headers["Content-Type"]).toBe("image/png");
});

// --- REL-05: uncertain saves, unsent text, reconnect (P0-07) ---------------------------------

function flaky(failures: number, response: () => Response) {
  let left = failures;
  return () => {
    if (left > 0) {
      left -= 1;
      throw new TypeError("Failed to fetch"); // the connection dropped: outcome unknown
    }
    return response();
  };
}

test("a save with an unknown outcome keeps the text and Retry resends the same Operation-Id", async () => {
  const created = { ...entry, id: "e2", title: "Ferry", revision: 1 };
  const calls = routes({
    [`POST ${BASE}/lore`]: flaky(3, () => json(201, created)),
  });
  render(<GmPublishing campaignId={CID} members={members} />);
  const form = await screen.findByRole("form", { name: "New lore entry" });
  await userEvent.type(within(form).getByLabelText("Title"), "Ferry");
  await userEvent.click(
    within(form).getByRole("button", { name: "Add lore entry" }),
  );

  await vi.waitFor(() =>
    expect(within(form).getByRole("status")).toHaveTextContent(
      /not saved yet/i,
    ),
  );
  expect(within(form).getByRole("status")).toHaveTextContent(
    /may or may not have reached the server/i,
  );
  expect(within(form).getByLabelText("Title")).toHaveValue("Ferry"); // nothing is lost

  await userEvent.click(
    within(form).getByRole("button", { name: "Retry sending" }),
  );
  await within(form).findByText(/saved/i, { selector: "[role=status]" });
  expect(within(form).getByLabelText("Title")).toHaveValue(""); // reset after a real save
  const posts = calls.filter(
    (c) => c.method === "POST" && c.url === `${BASE}/lore`,
  );
  expect(posts).toHaveLength(4); // 1 + 2 automatic retries, then the user's retry
  expect(new Set(posts.map((c) => c.headers["Operation-Id"])).size).toBe(1);
  expect(
    posts.every((c) => (c.body as { title: string }).title === "Ferry"),
  ).toBe(true);
});

test("an editor with unsent changes warns before the page unloads", async () => {
  routes({ [`POST ${BASE}/lore`]: () => json(201, { ...entry, id: "e3" }) });
  render(<GmPublishing campaignId={CID} members={members} />);
  const form = await screen.findByRole("form", { name: "New lore entry" });
  const unload = () => {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };
  expect(unload()).toBe(false);
  await userEvent.type(within(form).getByLabelText("Summary"), "draft");
  expect(within(form).getByRole("status")).toHaveTextContent(
    /unsaved changes/i,
  );
  expect(unload()).toBe(true);
  await userEvent.type(within(form).getByLabelText("Title"), "Ferry");
  await userEvent.click(
    within(form).getByRole("button", { name: "Add lore entry" }),
  );
  await within(form).findByText(/saved/i, { selector: "[role=status]" });
  expect(unload()).toBe(false);
});

test("the GM view reloads committed state when the connection comes back", async () => {
  const calls = routes();
  render(<GmPublishing campaignId={CID} members={members} />);
  await screen.findByRole("list", { name: "Lore entries" });
  const loads = () =>
    calls.filter((c) => c.method === "GET" && c.url === `${BASE}/lore`).length;
  const before = loads();
  window.dispatchEvent(new Event("online"));
  await vi.waitFor(() => expect(loads()).toBe(before + 1));
});

// --- P0-07 review: retries never change the action, never duplicate it --------------------

const reused = () =>
  json(409, {
    error: { code: "operation_id_reused", message: "Reused.", request_id: "r" },
  });

test("a retried edit resends the revision it was based on, even after the list reloaded", async () => {
  let current = entry;
  const calls = mockApi({
    [`GET ${BASE}/lore`]: () => json(200, [current]),
    [`GET ${BASE}/publications`]: () => json(200, []),
    [`GET ${BASE}/assets`]: () => json(200, []),
    [`PATCH ${BASE}/lore/e1`]: flaky(3, () =>
      json(200, { ...entry, revision: 3 }),
    ),
  });
  render(<GmPublishing campaignId={CID} members={members} />);
  const lore = await screen.findByRole("list", { name: "Lore entries" });
  await userEvent.click(
    within(lore).getByRole("button", { name: "Edit Old Mill" }),
  );
  const edit = screen.getByRole("form", { name: "Edit Old Mill" });
  await userEvent.type(within(edit).getByLabelText("Summary"), "!");
  await userEvent.click(within(edit).getByRole("button", { name: "Save" }));
  await vi.waitFor(() =>
    expect(within(edit).getByRole("status")).toHaveTextContent(
      /not saved yet/i,
    ),
  );

  current = { ...entry, summary: "A ruined mill!", revision: 3 }; // the first PATCH did apply
  window.dispatchEvent(new Event("online"));
  await vi.waitFor(() =>
    expect(screen.getByText("Old Mill (revision 3)")).toBeInTheDocument(),
  );
  await userEvent.click(
    within(edit).getByRole("button", { name: "Retry sending" }),
  );
  await vi.waitFor(() =>
    expect(calls.filter((c) => c.method === "PATCH")).toHaveLength(4),
  );
  const patches = calls.filter((c) => c.method === "PATCH");
  expect(
    patches.map(
      (c) => (c.body as { expected_revision: number }).expected_revision,
    ),
  ).toEqual([2, 2, 2, 2]);
  expect(new Set(patches.map((c) => c.headers["Operation-Id"])).size).toBe(1);
});

test("changing text after an unknown outcome reuses the key and reports an earlier save", async () => {
  let posts = 0;
  const calls = routes({
    [`POST ${BASE}/lore`]: () => {
      posts += 1;
      if (posts <= 3) throw new TypeError("Failed to fetch");
      return reused(); // the first attempt had been applied
    },
  });
  render(<GmPublishing campaignId={CID} members={members} />);
  const form = await screen.findByRole("form", { name: "New lore entry" });
  await userEvent.type(within(form).getByLabelText("Title"), "Ferry");
  await userEvent.click(
    within(form).getByRole("button", { name: "Add lore entry" }),
  );
  await vi.waitFor(() =>
    expect(within(form).getByRole("status")).toHaveTextContent(
      /not saved yet/i,
    ),
  );

  await userEvent.type(within(form).getByLabelText("Title"), " Toll");
  await userEvent.click(
    within(form).getByRole("button", { name: "Add lore entry" }),
  );
  await within(form).findByText(/earlier save reached the server/i);
  const sent = calls.filter(
    (c) => c.method === "POST" && c.url === `${BASE}/lore`,
  );
  expect(new Set(sent.map((c) => c.headers["Operation-Id"])).size).toBe(1); // never a 2nd entry
  expect(within(form).getByLabelText("Title")).toHaveValue("Ferry Toll"); // the text is kept
});

test("a rate limit or server error keeps the key; a rejected request does not", async () => {
  const answers = [
    () =>
      json(429, {
        error: { code: "rate_limited", message: "Slow down.", request_id: "r" },
      }),
    () =>
      json(500, {
        error: { code: "internal_error", message: "Oops.", request_id: "r" },
      }),
    () =>
      json(422, {
        error: { code: "validation_failed", message: "Bad.", request_id: "r" },
      }),
    () => json(201, { ...entry, id: "e2", title: "Ferry" }),
  ];
  const calls = routes({ [`POST ${BASE}/lore`]: () => answers.shift()!() });
  render(<GmPublishing campaignId={CID} members={members} />);
  const form = await screen.findByRole("form", { name: "New lore entry" });
  await userEvent.type(within(form).getByLabelText("Title"), "Ferry");
  for (let i = 0; i < 4; i += 1) {
    await userEvent.click(
      within(form).getByRole("button", { name: "Add lore entry" }),
    );
    await vi.waitFor(() =>
      expect(
        within(form).getByRole("button", { name: "Add lore entry" }),
      ).toBeEnabled(),
    );
  }
  const keys = calls
    .filter((c) => c.method === "POST" && c.url === `${BASE}/lore`)
    .map((c) => c.headers["Operation-Id"]);
  expect(keys).toHaveLength(4);
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).toBe(keys[0]);
  expect(keys[3]).not.toBe(keys[0]); // after a definite rejection, a new attempt is a new action
});

test("saving cannot be submitted twice while a save is in flight", async () => {
  let release: (r: Response) => void = () => {};
  const calls = routes({
    [`POST ${BASE}/lore`]: (() =>
      new Promise<Response>(
        (resolve) => (release = resolve),
      )) as unknown as () => Response,
  });
  render(<GmPublishing campaignId={CID} members={members} />);
  const form = await screen.findByRole("form", { name: "New lore entry" });
  await userEvent.type(within(form).getByLabelText("Title"), "Ferry");
  const add = within(form).getByRole("button", { name: "Add lore entry" });
  await userEvent.click(add);
  expect(add).toBeDisabled();
  await userEvent.type(within(form).getByLabelText("Title"), "{Enter}"); // implicit submit
  fireEvent.submit(form); // e.g. a script or an assistive technology submitting directly
  release(json(201, { ...entry, id: "e2", title: "Ferry" }));
  await within(form).findByText(/^saved\./i);
  expect(
    calls.filter((c) => c.method === "POST" && c.url === `${BASE}/lore`),
  ).toHaveLength(1);
});
