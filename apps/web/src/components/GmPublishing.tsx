import { useCallback, useEffect, useState, type FormEvent } from "react";
import { NetworkError, type Schemas } from "../api/client";
import { endpoints } from "../api/endpoints";
import { useOnReconnect, useUnsavedWarning } from "../connection";
import { ErrorMessage } from "./ErrorMessage";

type Entry = Schemas["GmLoreEntryView"];
type Publication = Schemas["GmPublicationView"];
type Member = Schemas["MemberView"];
type Field = "summary" | "body";
type LoreValues = { title: string; summary: string; body: string; gm_secret: string };

const EMPTY: LoreValues = { title: "", summary: "", body: "", gm_secret: "" };

/** GM-only: private lore, images, and explicit previewed publication to players. */
export function GmPublishing({ campaignId, members }: { campaignId: string; members: Member[] }) {
  const [entries, setEntries] = useState<Entry[]>([]);
  const [publications, setPublications] = useState<Publication[]>([]);
  const [assets, setAssets] = useState<Schemas["GmAssetView"][]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [publishing, setPublishing] = useState<string | null>(null);
  const [republishing, setRepublishing] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);

  const reload = useCallback(async () => {
    try {
      const [e, p, a] = await Promise.all([
        endpoints.lore(campaignId),
        endpoints.publications(campaignId),
        endpoints.assets(campaignId),
      ]);
      setEntries(e);
      setPublications(p);
      setAssets(a);
      setError(null);
    } catch (err) {
      setError(err);
    }
  }, [campaignId]);

  useEffect(() => {
    void reload();
  }, [reload]);
  useOnReconnect(() => void reload()); // committed state may have moved on meanwhile

  async function run(action: () => Promise<unknown>): Promise<boolean> {
    try {
      await action();
      await reload();
      return true;
    } catch (err) {
      setError(err);
      return false;
    }
  }

  const nameOf = (membershipId: string) =>
    members.find((m) => m.membership_id === membershipId)?.display_name ?? "removed member";

  return (
    <>
      <ErrorMessage error={error} />
      <h3>Lore (private to you)</h3>
      <ul aria-label="Lore entries">
        {entries.map((entry) => (
          <li key={entry.id}>
            {entry.title} (revision {entry.revision}){" "}
            <button type="button" aria-label={`Edit ${entry.title}`}
              onClick={() => setEditing(editing === entry.id ? null : entry.id)}>Edit</button>
            <button type="button" aria-label={`Publish ${entry.title}`}
              onClick={() => setPublishing(publishing === entry.id ? null : entry.id)}>Publish…</button>
            {editing === entry.id && (
              <LoreForm
                name={`Edit ${entry.title}`}
                initial={entry}
                submitLabel="Save"
                save={async (values, operationId) => {
                  await endpoints.updateLore(
                    campaignId,
                    entry.id,
                    { expected_revision: entry.revision, ...values },
                    operationId,
                  );
                  await reload();
                  setEditing(null);
                }}
              />
            )}
            {publishing === entry.id && (
              <PublishForm
                campaignId={campaignId}
                entry={entry}
                members={members.filter((m) => m.status === "active")}
                assets={assets}
                onConfirm={(expectedSourceRevision, settings) =>
                  run(() =>
                    endpoints.publish(campaignId, {
                      source_id: entry.id,
                      expected_source_revision: expectedSourceRevision,
                      ...settings,
                    }),
                  ).then((ok) => ok && setPublishing(null))
                }
                onError={setError}
              />
            )}
          </li>
        ))}
      </ul>
      <LoreForm name="New lore entry" initial={EMPTY} submitLabel="Add lore entry" resetOnSubmit
        save={async (values, operationId) => {
          await endpoints.createLore(campaignId, values, operationId);
          await reload();
        }} />

      <h3>Images (private until attached to a publication)</h3>
      <ul aria-label="Images">
        {assets.map((a) => (
          <li key={a.id}>{a.label} ({a.width}×{a.height}, {a.media_type})</li>
        ))}
      </ul>
      <UploadForm onUpload={(label, file) => run(() => endpoints.uploadAsset(campaignId, label, file))} />

      <h3>Publications</h3>
      <ul aria-label="Publications">
        {publications.map((p) => (
          <li key={p.id}>
            <strong>{p.player_view.title}</strong> — {p.status},{" "}
            {p.audience === "all_players" ? "all players" : p.membership_ids.map(nameOf).join(", ") || "nobody"}
            {p.stale && <em> — source changed since publishing</em>}{" "}
            <button type="button" aria-label={`Republish ${p.source_title}`}
              onClick={() => setRepublishing(republishing === p.id ? null : p.id)}>Republish…</button>
            {p.status === "published" && (
              <button type="button" aria-label={`Unpublish ${p.source_title}`}
                onClick={() => run(() => endpoints.unpublish(campaignId, p.id, p.revision))}>
                Unpublish
              </button>
            )}
            {republishing === p.id && entries.some((e) => e.id === p.source_id) && (
              <PublishForm
                campaignId={campaignId}
                entry={entries.find((e) => e.id === p.source_id)!}
                members={members.filter((m) => m.status === "active")}
                assets={assets}
                republish={p}
                onConfirm={(expectedSourceRevision, settings) =>
                  run(() =>
                    endpoints.republish(campaignId, p.id, {
                      expected_revision: p.revision,
                      expected_source_revision: expectedSourceRevision,
                      ...settings,
                    }),
                  ).then((ok) => ok && setRepublishing(null))
                }
                onError={setError}
              />
            )}
          </li>
        ))}
      </ul>
    </>
  );
}

type SaveStatus =
  | { kind: "idle" }
  | { kind: "saving" }
  | { kind: "saved" }
  | { kind: "failed"; error: unknown }
  // The connection dropped: the server may or may not have applied it. Kept with its key,
  // so retrying is safe (the server applies one Operation-Id at most once, ADR-0007).
  | { kind: "uncertain"; values: LoreValues; operationId: string };

const sameValues = (a: LoreValues, b: LoreValues) =>
  a.title === b.title && a.summary === b.summary && a.body === b.body && a.gm_secret === b.gm_secret;

/** Text editor with explicit states (REL-05): unsaved changes, saving, saved, failed, and
 * "not saved yet" when the outcome is unknown. Unsent text stays in memory only. */
function LoreForm(props: {
  name: string;
  initial: LoreValues;
  submitLabel: string;
  resetOnSubmit?: boolean;
  /** Throws on failure; a NetworkError means the outcome is unknown. */
  save: (values: LoreValues, operationId: string) => Promise<void>;
}) {
  const initial: LoreValues = {
    title: props.initial.title,
    summary: props.initial.summary,
    body: props.initial.body,
    gm_secret: props.initial.gm_secret,
  };
  const [values, setValues] = useState<LoreValues>(initial);
  const [baseline, setBaseline] = useState<LoreValues>(initial);
  const [status, setStatus] = useState<SaveStatus>({ kind: "idle" });
  const dirty = !sameValues(values, baseline);
  useUnsavedWarning(dirty || status.kind === "uncertain");
  const set = (key: keyof LoreValues) => (e: { target: { value: string } }) =>
    setValues((v) => ({ ...v, [key]: e.target.value }));

  async function send(payload: LoreValues, operationId: string) {
    setStatus({ kind: "saving" });
    try {
      await props.save(payload, operationId);
      const next = props.resetOnSubmit ? EMPTY : payload;
      setBaseline(next);
      setValues((current) => (sameValues(current, payload) ? next : current));
      setStatus({ kind: "saved" });
    } catch (error) {
      setStatus(
        error instanceof NetworkError
          ? { kind: "uncertain", values: payload, operationId }
          : { kind: "failed", error },
      );
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    // Saving the same text again after an unknown outcome is the same action: same key.
    const again = status.kind === "uncertain" && sameValues(status.values, values);
    void send(values, again ? status.operationId : crypto.randomUUID());
  }

  return (
    <form aria-label={props.name} onSubmit={submit}>
      <p role="status" aria-live="polite">
        {status.kind === "uncertain"
          ? "Not saved yet: the connection dropped, so this change may or may not have reached " +
            "the server. Your text is kept here. Retrying is safe: it cannot be applied twice."
          : status.kind === "saving"
            ? "Saving…"
            : dirty
              ? "Unsaved changes."
              : status.kind === "saved"
                ? "Saved."
                : ""}
      </p>
      {status.kind === "failed" && <ErrorMessage error={status.error} />}
      {status.kind === "uncertain" && (
        <button type="button" onClick={() => void send(status.values, status.operationId)}>
          Retry sending
        </button>
      )}
      <label>Title <input value={values.title} onChange={set("title")} required maxLength={200} /></label>
      <label>Summary <textarea value={values.summary} onChange={set("summary")} maxLength={20000} /></label>
      <label>Body <textarea value={values.body} onChange={set("body")} maxLength={100000} /></label>
      <label>GM secret (never published)
        <textarea value={values.gm_secret} onChange={set("gm_secret")} maxLength={100000} />
      </label>
      <button type="submit">{props.submitLabel}</button>
    </form>
  );
}

type PublishSettings = Omit<Schemas["PublishRequest"], "source_id" | "expected_source_revision">;

/** Choose fields/audience/image, preview the exact player view, then confirm. Confirming
 * sends the previewed source revision, so a concurrent source edit is a 409, not a leak. */
function PublishForm(props: {
  campaignId: string;
  entry: Entry;
  members: Member[];
  assets: Schemas["GmAssetView"][];
  republish?: Publication;
  onConfirm: (expectedSourceRevision: number, settings: PublishSettings) => Promise<unknown>;
  onError: (error: unknown) => void;
}) {
  const initial = props.republish;
  const [fields, setFields] = useState<Set<Field>>(new Set(initial?.fields ?? []));
  const [audience, setAudience] = useState<"all_players" | "selected">(
    initial?.audience ?? "all_players",
  );
  const [selected, setSelected] = useState<Set<string>>(new Set(initial?.membership_ids ?? []));
  const [assetId, setAssetId] = useState(initial?.asset_id ?? "");
  const [preview, setPreview] = useState<Schemas["PreviewView"] | null>(null);
  const verb = initial ? "Republish" : "Publish";

  const toggle = <T,>(set: Set<T>, value: T) => {
    const next = new Set(set);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    return next;
  };
  const settings = (): PublishSettings => ({
    fields: (["summary", "body"] as const).filter((f) => fields.has(f)),
    audience,
    membership_ids:
      audience === "selected"
        ? props.members.map((m) => m.membership_id).filter((id) => selected.has(id))
        : [],
    asset_id: assetId || null,
  });
  const change = () => setPreview(null); // any change invalidates the shown preview

  async function showPreview() {
    try {
      setPreview(
        await endpoints.previewPublication(props.campaignId, {
          source_id: props.entry.id,
          expected_source_revision: props.entry.revision,
          ...settings(),
        }),
      );
    } catch (err) {
      props.onError(err);
    }
  }

  return (
    <form aria-label={`${verb} ${props.entry.title}`} onSubmit={(e) => e.preventDefault()}>
      <fieldset onChange={change}>
        <legend>Published fields (the title is always shown; the GM secret never is)</legend>
        {(["summary", "body"] as const).map((f) => (
          <label key={f}>
            <input type="checkbox" checked={fields.has(f)}
              onChange={() => setFields((s) => toggle(s, f))} />
            Include {f}
          </label>
        ))}
      </fieldset>
      <fieldset onChange={change}>
        <legend>Audience</legend>
        <label>
          <input type="radio" name="audience" checked={audience === "all_players"}
            onChange={() => setAudience("all_players")} />
          All players
        </label>
        <label>
          <input type="radio" name="audience" checked={audience === "selected"}
            onChange={() => setAudience("selected")} />
          Selected players
        </label>
        {audience === "selected" &&
          props.members.map((m) => (
            <label key={m.membership_id}>
              <input type="checkbox" checked={selected.has(m.membership_id)}
                onChange={() => setSelected((s) => toggle(s, m.membership_id))} />
              {m.display_name}
            </label>
          ))}
      </fieldset>
      <label>
        Image
        <select value={assetId} onChange={(e) => { setAssetId(e.target.value); change(); }}>
          <option value="">No image</option>
          {props.assets.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
        </select>
      </label>
      <button type="button" onClick={() => void showPreview()}>Preview</button>
      <button type="button" disabled={!preview}
        onClick={() => preview && void props.onConfirm(preview.source_revision, settings())}>
        {verb}
      </button>
      {preview && (
        <section aria-label="Player preview">
          <p>Players will see exactly this:</p>
          <h4>{preview.player_view.title}</h4>
          {preview.player_view.summary && <p>{preview.player_view.summary}</p>}
          {preview.player_view.body && (
            <p style={{ whiteSpace: "pre-wrap" }}>{preview.player_view.body}</p>
          )}
          {preview.player_view.has_asset && <p>(with the selected image)</p>}
        </section>
      )}
    </form>
  );
}

function UploadForm({ onUpload }: { onUpload: (label: string, file: File) => Promise<unknown> }) {
  const [label, setLabel] = useState("");
  const [file, setFile] = useState<File | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file) return;
    await onUpload(label, file);
    setLabel("");
  }

  return (
    <form aria-label="Upload image" onSubmit={submit}>
      <label>Image label <input value={label} onChange={(e) => setLabel(e.target.value)} required maxLength={200} /></label>
      <label>Image file
        <input type="file" accept="image/png,image/jpeg,image/webp"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      </label>
      <button type="submit">Upload</button>
    </form>
  );
}
