// Operator status client. Hand-written for P0-01; generated OpenAPI types replace
// hand-written API types from P0-02 onward.

export type ServerStatus = {
  api: "online" | "unreachable";
  database: "ready" | "not_ready" | "unknown";
};

const requestInit: RequestInit = { credentials: "same-origin", cache: "no-store" };

export async function fetchServerStatus(): Promise<ServerStatus> {
  try {
    const health = await fetch("/api/v1/health", requestInit);
    if (!health.ok) return { api: "unreachable", database: "unknown" };
  } catch {
    return { api: "unreachable", database: "unknown" };
  }

  try {
    const ready = await fetch("/api/v1/ready", requestInit);
    if (ready.status === 200) return { api: "online", database: "ready" };
    if (ready.status === 503) return { api: "online", database: "not_ready" };
  } catch {
    // The API answered health but readiness failed in transit: report unknown.
  }
  return { api: "online", database: "unknown" };
}
