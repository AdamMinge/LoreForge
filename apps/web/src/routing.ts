import { useEffect, useState } from "react";

export type Route =
  | { name: "home" }
  | { name: "campaign"; campaignId: string }
  | { name: "invite"; token: string };

export function parseHash(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/");
  if (parts[0] === "campaigns" && parts[1]) return { name: "campaign", campaignId: parts[1] };
  if (parts[0] === "invite" && parts[1]) return { name: "invite", token: parts[1] };
  return { name: "home" };
}

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseHash(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

export function navigate(hash: string): void {
  window.location.hash = hash;
}
