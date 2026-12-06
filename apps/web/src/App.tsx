import { useCallback, useEffect, useState } from "react";
import { ApiError, UNAUTHENTICATED_EVENT, setCsrfToken, type Schemas } from "./api/client";
import { endpoints } from "./api/endpoints";
import { CampaignList } from "./components/CampaignList";
import { CampaignPage } from "./components/CampaignPage";
import { ErrorMessage } from "./components/ErrorMessage";
import { LoginForm } from "./components/LoginForm";
import { RedeemInvitation } from "./components/RedeemInvitation";
import { ServerStatus } from "./components/ServerStatus";
import { useRoute } from "./routing";

type Auth =
  | { status: "loading" }
  | { status: "anonymous" }
  | { status: "signed_in"; me: Schemas["MeResponse"] }
  | { status: "error"; error: unknown };

export function App() {
  const [auth, setAuth] = useState<Auth>({ status: "loading" });
  const route = useRoute();

  const refresh = useCallback(async () => {
    try {
      const me = await endpoints.me();
      setCsrfToken(me.csrf_token);
      setAuth({ status: "signed_in", me });
    } catch (error) {
      setCsrfToken(null);
      if (error instanceof ApiError && error.status === 401) setAuth({ status: "anonymous" });
      else setAuth({ status: "error", error });
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    // The session ended elsewhere: drop all signed-in state (no /me refetch, so no loop).
    const signedOut = () => {
      setCsrfToken(null);
      setAuth({ status: "anonymous" });
    };
    window.addEventListener(UNAUTHENTICATED_EVENT, signedOut);
    return () => window.removeEventListener(UNAUTHENTICATED_EVENT, signedOut);
  }, []);

  async function signOut() {
    try {
      await endpoints.logout();
    } finally {
      setCsrfToken(null);
      setAuth({ status: "anonymous" });
      window.location.hash = "";
    }
  }

  const signedIn = auth.status === "signed_in";
  let content;
  if (auth.status === "loading") content = <p>Loading…</p>;
  else if (auth.status === "error")
    content = (
      <>
        <ErrorMessage error={auth.error} />
        <button type="button" onClick={() => void refresh()}>Retry</button>
      </>
    );
  else if (route.name === "invite")
    content = <RedeemInvitation token={route.token} signedIn={signedIn} onJoined={refresh} />;
  else if (!signedIn) content = <LoginForm onSignedIn={refresh} />;
  else if (route.name === "campaign") content = <CampaignPage campaignId={route.campaignId} />;
  else content = <CampaignList isOwner={auth.me.is_workspace_owner} />;

  return (
    <main>
      <header>
        <h1><a href="#/">Loreforge</a></h1>
        {signedIn && (
          <p>
            Signed in as {auth.me.account.display_name}{" "}
            <button type="button" onClick={() => void signOut()}>Sign out</button>
          </p>
        )}
      </header>
      {content}
      <footer>
        <ServerStatus />
      </footer>
    </main>
  );
}
