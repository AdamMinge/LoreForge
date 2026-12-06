import { useState, type FormEvent } from "react";
import { setCsrfToken } from "../api/client";
import { endpoints } from "../api/endpoints";
import { navigate } from "../routing";
import { ErrorMessage } from "./ErrorMessage";

type Props = { token: string; signedIn: boolean; onJoined: () => void };

export function RedeemInvitation({ token, signedIn, onJoined }: Props) {
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      const result = await endpoints.redeem(
        signedIn
          ? { token }
          : { token, new_account: { email, password, display_name: displayName } },
      );
      if (result.csrf_token) setCsrfToken(result.csrf_token);
      setPassword("");
      onJoined();
      navigate(`#/campaigns/${result.campaign.id}`);
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label="Accept invitation">
      <h2>Campaign invitation</h2>
      {signedIn ? (
        <p>Join this campaign with your current account.</p>
      ) : (
        <>
          <p>Create your account to join. Already have one? Sign in first, then reopen this link.</p>
          <label>
            E-mail
            <input type="email" autoComplete="username" value={email} required
              onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label>
            Display name
            <input value={displayName} required maxLength={100}
              onChange={(e) => setDisplayName(e.target.value)} />
          </label>
          <label>
            Password (at least 12 characters)
            <input type="password" autoComplete="new-password" value={password} required
              minLength={12} onChange={(e) => setPassword(e.target.value)} />
          </label>
        </>
      )}
      <button type="submit" disabled={pending}>{pending ? "Joining…" : "Join campaign"}</button>
      <ErrorMessage error={error} />
    </form>
  );
}
