import { useEffect, useRef, useState } from "react";
import { ApiError, type Schemas } from "../api/client";
import { endpoints, handoutAssetUrl } from "../api/endpoints";
import { useOnReconnect } from "../connection";

type Props = {
  campaignId: string;
  /** Poll interval; the server answers 304 when nothing visible changed. */
  intervalMs?: number;
  /** Called once when the server says the campaign is no longer accessible (404). */
  onRevoked: () => void;
};

/** The player's published view: only what the server's feed returns, refreshed by polling. */
export function Handouts({ campaignId, intervalMs = 3000, onRevoked }: Props) {
  const [handouts, setHandouts] = useState<Schemas["HandoutView"][] | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [connectionLost, setConnectionLost] = useState(false);
  const onRevokedRef = useRef(onRevoked);
  onRevokedRef.current = onRevoked;
  const wakeRef = useRef<() => void>(() => {});
  useOnReconnect(() => wakeRef.current()); // poll at once when the connection is back

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let etag: string | null = null;
    let inFlight = false;
    let stopped = false;

    async function poll() {
      inFlight = true;
      clearTimeout(timer);
      try {
        const result = await endpoints.feed(campaignId, etag);
        if (cancelled) return;
        if (result.changed) {
          etag = result.etag;
          setHandouts(result.data.handouts);
        }
        setLastUpdated(new Date());
        setConnectionLost(false);
      } catch (error) {
        if (cancelled) return;
        if (error instanceof ApiError && error.status === 401) {
          // Signed out or expired (the app returns to sign-in): drop the view and stop.
          setHandouts(null);
          stopped = true;
          return;
        }
        if (error instanceof ApiError && error.status === 404) {
          // Access was revoked (or never existed): drop everything we hold and stop.
          etag = null;
          setHandouts(null);
          stopped = true;
          onRevokedRef.current();
          return;
        }
        setConnectionLost(true); // keep the last known view and keep retrying
      } finally {
        inFlight = false;
      }
      if (!cancelled) timer = setTimeout(() => void poll(), intervalMs);
    }

    wakeRef.current = () => {
      if (!cancelled && !stopped && !inFlight) void poll();
    };
    setHandouts(null);
    void poll();
    return () => {
      cancelled = true;
      wakeRef.current = () => {};
      clearTimeout(timer);
    };
  }, [campaignId, intervalMs]);

  return (
    <section aria-label="Shared handouts">
      <h3>Handouts</h3>
      {connectionLost && (
        <p role="status">Connection lost — showing last known view. Retrying…</p>
      )}
      {lastUpdated && <p>Last updated {lastUpdated.toLocaleTimeString()}</p>}
      {handouts === null ? (
        <p>Loading…</p>
      ) : handouts.length === 0 ? (
        <p>Nothing has been shared with you yet.</p>
      ) : (
        <ul aria-label="Handouts">
          {handouts.map((h) => (
            <li key={h.id}>
              <article>
                <h4>{h.title}</h4>
                {h.summary && <p>{h.summary}</p>}
                {h.body && <p style={{ whiteSpace: "pre-wrap" }}>{h.body}</p>}
                {h.has_asset && (
                  <img
                    src={`${handoutAssetUrl(campaignId, h.id)}?v=${encodeURIComponent(h.published_at)}`}
                    alt={h.title}
                    style={{ maxWidth: "100%" }}
                  />
                )}
              </article>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
