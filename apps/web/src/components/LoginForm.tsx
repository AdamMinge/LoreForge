import { useState, type FormEvent } from "react";
import { setCsrfToken } from "../api/client";
import { endpoints } from "../api/endpoints";
import { ErrorMessage } from "./ErrorMessage";

export function LoginForm({ onSignedIn }: { onSignedIn: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      const result = await endpoints.login({ email, password });
      setCsrfToken(result.csrf_token);
      setPassword("");
      onSignedIn();
    } catch (err) {
      setError(err);
    } finally {
      setPending(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label="Sign in">
      <h2>Sign in</h2>
      <label>
        E-mail
        <input type="email" autoComplete="username" value={email} required
          onChange={(e) => setEmail(e.target.value)} />
      </label>
      <label>
        Password
        <input type="password" autoComplete="current-password" value={password} required
          onChange={(e) => setPassword(e.target.value)} />
      </label>
      <button type="submit" disabled={pending}>{pending ? "Signing in…" : "Sign in"}</button>
      <ErrorMessage error={error} />
    </form>
  );
}
