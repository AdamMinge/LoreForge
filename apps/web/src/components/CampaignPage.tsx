import { useCallback, useEffect, useState, type FormEvent } from "react";
import type { Schemas } from "../api/client";
import { endpoints, type CampaignView, type CharacterView } from "../api/endpoints";
import { ErrorMessage } from "./ErrorMessage";
import { Dice } from "./Dice";
import { GmPublishing } from "./GmPublishing";
import { Handouts } from "./Handouts";

export function CampaignPage({ campaignId }: { campaignId: string }) {
  const [campaign, setCampaign] = useState<CampaignView | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [revoked, setRevoked] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setCampaign(null);
    setError(null);
    setRevoked(false);
    endpoints.campaign(campaignId).then(
      (result) => !cancelled && setCampaign(result),
      (err: unknown) => !cancelled && setError(err),
    );
    return () => {
      cancelled = true;
    };
  }, [campaignId]);

  if (revoked) return <p role="alert">You no longer have access to this campaign.</p>;
  if (error) return <ErrorMessage error={error} />;
  if (!campaign) return <p>Loading…</p>;
  return (
    <section aria-label="Campaign">
      <h2>{campaign.name}</h2>
      {campaign.role === "gm" ? (
        <GmCampaignPanel campaign={campaign} />
      ) : (
        <PlayerCampaignPanel campaignId={campaign.id} onRevoked={() => setRevoked(true)} />
      )}
    </section>
  );
}

function PlayerCampaignPanel(props: { campaignId: string; onRevoked: () => void }) {
  const { campaignId } = props;
  const [characters, setCharacters] = useState<CharacterView[] | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    endpoints.characters(campaignId).then(setCharacters, setError);
  }, [campaignId]);

  return (
    <>
      <h3>Your characters</h3>
      <ErrorMessage error={error} />
      {characters?.length === 0 && <p>No character has been assigned to you yet.</p>}
      <ul aria-label="Your characters">
        {characters?.map((c) => <li key={c.id}>{c.name}</li>)}
      </ul>
      <Handouts campaignId={campaignId} onRevoked={props.onRevoked} />
      <Dice campaignId={campaignId} onRevoked={props.onRevoked} />
    </>
  );
}

function GmCampaignPanel({ campaign }: { campaign: Schemas["GmCampaignView"] }) {
  const [members, setMembers] = useState<Schemas["MemberView"][]>([]);
  const [characters, setCharacters] = useState<CharacterView[]>([]);
  const [invitations, setInvitations] = useState<Schemas["InvitationView"][]>([]);
  const [inviteUrl, setInviteUrl] = useState<string | null>(null);
  const [characterName, setCharacterName] = useState("");
  const [error, setError] = useState<unknown>(null);

  const reload = useCallback(async () => {
    try {
      const [m, c, i] = await Promise.all([
        endpoints.members(campaign.id),
        endpoints.characters(campaign.id),
        endpoints.invitations(campaign.id),
      ]);
      setMembers(m);
      setCharacters(c);
      setInvitations(i);
      setError(null);
    } catch (err) {
      setError(err);
    }
  }, [campaign.id]);

  useEffect(() => {
    void reload();
  }, [reload]);

  async function run(action: () => Promise<unknown>) {
    try {
      await action();
      await reload();
    } catch (err) {
      setError(err);
    }
  }

  async function invite() {
    await run(async () => {
      const created = await endpoints.createInvitation(campaign.id);
      // A replayed (retried) request never returns the secret again: "" marks "created, link lost".
      setInviteUrl(created.token ? `${window.location.origin}/#/invite/${created.token}` : "");
    });
  }

  async function createCharacter(event: FormEvent) {
    event.preventDefault();
    await run(() => endpoints.createCharacter(campaign.id, { name: characterName }));
    setCharacterName("");
  }

  const nameOf = (accountId: string) =>
    members.find((m) => m.account_id === accountId)?.display_name ?? "unknown";
  const activeMembers = members.filter((m) => m.status === "active");

  return (
    <>
      <ErrorMessage error={error} />
      <h3>GM notes (private)</h3>
      <p>{campaign.gm_notes || "—"}</p>

      <h3>Members</h3>
      <ul aria-label="Members">
        {members.map((m) => (
          <li key={m.membership_id}>
            {m.display_name} ({m.status})
            {m.status === "active" && (
              <button
                type="button"
                aria-label={`Revoke ${m.display_name}`}
                onClick={() => run(() => endpoints.revokeMember(campaign.id, m.membership_id))}
              >
                Revoke
              </button>
            )}
            {m.status === "revoked" && (
              <button
                type="button"
                aria-label={`Reinstate ${m.display_name}`}
                onClick={() => run(() => endpoints.reinstateMember(campaign.id, m.membership_id))}
              >
                Reinstate
              </button>
            )}
          </li>
        ))}
      </ul>
      <button type="button" onClick={invite}>Create invitation link</button>
      {inviteUrl && (
        <p>
          Send this single-use link to one player (it is shown only once): <code>{inviteUrl}</code>
        </p>
      )}
      {inviteUrl === "" && (
        <p role="alert">
          The invitation was created, but its link can no longer be shown. Revoke it below and
          create a new one.
        </p>
      )}
      <h4>Invitations</h4>
      <ul aria-label="Invitations">
        {invitations.map((i, index) => (
          <li key={i.id}>
            Invitation {index + 1} ({i.status}, expires {new Date(i.expires_at).toLocaleString()})
            {i.status === "pending" && (
              <button
                type="button"
                aria-label={`Revoke invitation ${index + 1}`}
                onClick={() => run(() => endpoints.revokeInvitation(campaign.id, i.id))}
              >
                Revoke
              </button>
            )}
          </li>
        ))}
      </ul>

      <h3>Characters</h3>
      <ul aria-label="Characters">
        {characters.map((c) => (
          <li key={c.id}>
            {c.name}
            {"assigned_account_ids" in c && (
              <>
                {" — "}
                {c.assigned_account_ids.map(nameOf).join(", ") || "unassigned"}
                {activeMembers.length > 0 && (
                  <select
                    aria-label={`Assign ${c.name}`}
                    value=""
                    onChange={(e) =>
                      e.target.value &&
                      run(() => endpoints.assignCharacter(campaign.id, c.id, e.target.value))
                    }
                  >
                    <option value="">Assign to…</option>
                    {activeMembers.map((m) => (
                      <option key={m.account_id} value={m.account_id}>{m.display_name}</option>
                    ))}
                  </select>
                )}
              </>
            )}
          </li>
        ))}
      </ul>
      <GmPublishing campaignId={campaign.id} members={members} />
      <Dice campaignId={campaign.id} />

      <h3>Characters (spike)</h3>
      <form onSubmit={createCharacter} aria-label="New character">
        <label>
          New character name
          <input value={characterName} required maxLength={200}
            onChange={(e) => setCharacterName(e.target.value)} />
        </label>
        <button type="submit">Add character</button>
      </form>
    </>
  );
}
