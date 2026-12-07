// Dice for any campaign member. The server rolls every die (06-mechanics): this
// component sends only the expression, or a clearly labelled physical-roll report.
import { useEffect, useState, type FormEvent } from "react";
import type { Schemas } from "../api/client";
import { endpoints } from "../api/endpoints";
import { ErrorMessage } from "./ErrorMessage";

type Roll = Schemas["RollView"];

function describe(roll: Roll): string {
  const expression = roll.expression ?? "roll";
  return roll.kind === "server"
    ? `${expression} = ${roll.total} (rolled by the server: ${roll.dice.join(", ")})`
    : `${expression} = ${roll.total} (reported physical roll)`;
}

export function Dice({ campaignId }: { campaignId: string }) {
  const [rolls, setRolls] = useState<Roll[]>([]);
  const [expression, setExpression] = useState("1d20");
  const [declared, setDeclared] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [hint, setHint] = useState<string | null>(null);

  useEffect(() => {
    endpoints.rolls(campaignId).then(setRolls, setError);
  }, [campaignId]);

  async function submit(action: () => Promise<Roll>) {
    setBusy(true);
    setError(null);
    setHint(null);
    try {
      const created = await action();
      setRolls((previous) => [created, ...previous.filter((r) => r.id !== created.id)]);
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

  function report() {
    const total = Number.parseInt(declared, 10);
    if (Number.isNaN(total)) {
      setHint("Enter the total you rolled.");
      return;
    }
    const body = expression.trim()
      ? { expression, declared_total: total }
      : { declared_total: total };
    void submit(() => endpoints.reportRoll(campaignId, body));
  }

  return (
    <section aria-label="Dice">
      <h3>Dice</h3>
      <form onSubmit={roll}>
        <label>
          Dice expression
          <input value={expression} onChange={(e) => setExpression(e.target.value)} maxLength={32} />
        </label>
        <button type="submit" disabled={busy}>
          Roll
        </button>
        <label>
          Physical result
          <input
            inputMode="numeric"
            value={declared}
            onChange={(e) => setDeclared(e.target.value)}
          />
        </label>
        <button type="button" onClick={report} disabled={busy}>
          Report physical roll
        </button>
      </form>
      <ErrorMessage error={error} />
      {hint && <p role="alert">{hint}</p>}
      <ul aria-label="Roll history">
        {rolls.map((r) => (
          <li key={r.id}>{describe(r)}</li>
        ))}
      </ul>
    </section>
  );
}
