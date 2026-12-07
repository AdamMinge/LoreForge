// Dice for any campaign member. The server rolls every die (06-mechanics, ADR-0008):
// a roll sends only the expression; a physical roll is a separate, clearly labelled
// report naming who made it. The two forms are separate so Enter can never turn a
// report into a server roll.
import { useEffect, useState, type FormEvent } from "react";
import { ApiError, type Schemas } from "../api/client";
import { endpoints } from "../api/endpoints";
import { ErrorMessage } from "./ErrorMessage";

type Roll = Schemas["RollView"];

export function describeRoll(roll: Roll): string {
  const who = roll.character_name
    ? `${roll.actor_display_name} (${roll.character_name})`
    : roll.actor_display_name;
  const what = `${roll.expression ?? "roll"} = ${roll.total}`;
  return roll.kind === "server"
    ? `${who}: ${what} (rolled by the server: ${roll.dice.join(", ")})`
    : `${who}: ${what} (reported physical roll)`;
}

type Props = { campaignId: string; onRevoked?: () => void };

export function Dice({ campaignId, onRevoked }: Props) {
  const [rolls, setRolls] = useState<Roll[]>([]);
  const [expression, setExpression] = useState("1d20");
  const [reportedDice, setReportedDice] = useState("");
  const [declared, setDeclared] = useState("");
  const [latest, setLatest] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [hint, setHint] = useState<string | null>(null);

  useEffect(() => {
    endpoints.rolls(campaignId).then(setRolls, (err: unknown) => {
      if (err instanceof ApiError && err.status === 404) onRevoked?.();
      else setError(err);
    });
  }, [campaignId, onRevoked]);

  async function submit(action: () => Promise<Roll>) {
    setBusy(true);
    setError(null);
    setHint(null);
    try {
      const created = await action();
      setRolls((previous) => [created, ...previous.filter((r) => r.id !== created.id)]);
      setLatest(describeRoll(created));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  function roll(event: FormEvent) {
    event.preventDefault();
    void submit(() => endpoints.roll(campaignId, { expression }));
  }

  function report(event: FormEvent) {
    event.preventDefault();
    const total = Number.parseInt(declared, 10);
    if (!/^-?\d+$/.test(declared.trim()) || Number.isNaN(total)) {
      setHint("Enter the total you rolled.");
      return;
    }
    const diceRolled = reportedDice.trim();
    const body = diceRolled
      ? { expression: diceRolled, declared_total: total }
      : { declared_total: total };
    void submit(() => endpoints.reportRoll(campaignId, body));
  }

  return (
    <section aria-labelledby="dice-heading">
      <h3 id="dice-heading">Dice</h3>
      <form onSubmit={roll} aria-label="Server roll">
        <label>
          Dice expression
          <input
            value={expression}
            onChange={(e) => setExpression(e.target.value)}
            maxLength={32}
          />
        </label>
        <button type="submit" disabled={busy}>
          Roll
        </button>
      </form>
      <form onSubmit={report} aria-label="Physical roll report">
        <label>
          Dice rolled (optional)
          <input
            value={reportedDice}
            onChange={(e) => setReportedDice(e.target.value)}
            maxLength={32}
            placeholder="e.g. 3d6"
          />
        </label>
        <label>
          Physical result
          <input inputMode="numeric" value={declared} onChange={(e) => setDeclared(e.target.value)} />
        </label>
        <button type="submit" disabled={busy}>
          Report physical roll
        </button>
      </form>
      <ErrorMessage error={error} />
      {hint && <p role="alert">{hint}</p>}
      <p role="status" aria-live="polite">
        {latest}
      </p>
      <ul aria-label="Roll history">
        {rolls.map((r) => (
          <li key={r.id}>{describeRoll(r)}</li>
        ))}
      </ul>
    </section>
  );
}
