import { useEffect, useState, type FormEvent } from "react";
import type { Schemas } from "../api/client";
import { endpoints } from "../api/endpoints";
import { ErrorMessage } from "./ErrorMessage";

export function CampaignList({ isOwner }: { isOwner: boolean }) {
  const [campaigns, setCampaigns] = useState<Schemas["CampaignSummary"][] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [name, setName] = useState("");

  async function load() {
    try {
      setCampaigns(await endpoints.campaigns());
      setError(null);
    } catch (err) {
      setError(err);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  async function create(event: FormEvent) {
    event.preventDefault();
    try {
      await endpoints.createCampaign({ name });
      setName("");
      await load();
    } catch (err) {
      setError(err);
    }
  }

  return (
    <section aria-label="Campaigns">
      <h2>Campaigns</h2>
      <ErrorMessage error={error} />
      {campaigns === null && !error && <p>Loading…</p>}
      {campaigns?.length === 0 && <p>No campaigns yet.</p>}
      <ul>
        {campaigns?.map((c) => (
          <li key={c.id}>
            <a href={`#/campaigns/${c.id}`}>{c.name}</a> ({c.role === "gm" ? "GM" : "player"})
          </li>
        ))}
      </ul>
      {isOwner && (
        <form onSubmit={create} aria-label="New campaign">
          <label>
            New campaign name
            <input value={name} required maxLength={200} onChange={(e) => setName(e.target.value)} />
          </label>
          <button type="submit">Create campaign</button>
        </form>
      )}
    </section>
  );
}
