import { useEffect, useState } from "react";
import { fetchServerStatus, type ServerStatus as Status } from "../api/health";

const databaseLabel: Record<Status["database"], string> = {
  ready: "Database: ready",
  not_ready: "Database: not ready",
  unknown: "Database: unknown",
};

export function ServerStatus() {
  const [status, setStatus] = useState<Status | null>(null);

  useEffect(() => {
    let cancelled = false;
    void fetchServerStatus().then((result) => {
      if (!cancelled) setStatus(result);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <section role="status" aria-live="polite" aria-label="Server status">
      {status === null && <p>Checking server…</p>}
      {status?.api === "unreachable" && (
        <p>Server unreachable. Check that the Loreforge server is running.</p>
      )}
      {status?.api === "online" && (
        <ul>
          <li>Server: online</li>
          <li>{databaseLabel[status.database]}</li>
        </ul>
      )}
    </section>
  );
}
