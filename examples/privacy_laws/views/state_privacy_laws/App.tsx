import { useMemo, useState } from "react";
import { rows, useEditable, useTable } from "exuvia";
import { Made, Site } from "./Exuvia";
import { TILES } from "./tiles";
import "./styles.css";

type Field = "effective_date" | "threshold" | "cure_days";

interface Answer {
  state: string;
  field: Field;
  value: string | null;
  status: string;
  found_value: string | null;
  better_value: string | null;
  why: string | null;
  quote: string | null;
  official: boolean | null;
  url: string | null;
  note: string | null;
  read_on: string | null;
}

interface Change {
  seen_on: string;
  state: string;
  field: Field;
  before: string;
  after: string;
  url: string;
}

const FIELDS: Field[] = ["effective_date", "threshold", "cure_days"];
const ASKS: Record<Field, string> = {
  effective_date: "When it takes effect",
  threshold: "Consumers’ data that brings a business under it",
  cure_days: "Days a business must be given to fix a violation",
};
const TRUSTED = new Set(["checked", "corrected"]);
const STATUS: Record<string, string> = {
  checked: "The quote is on the page, and a second model could not refute the answer",
  corrected: "Entered by a person",
  disputed: "A second model disagrees",
  "not confirmed": "The quote is on the page, and a second model could not settle whether the answer still holds",
  "quote not found": "The quote is not on the page it is said to be from",
  "page did not open": "The page could not be opened again to check the quote",
  "not judged": "The quote is on the page, and no second model has looked at the answer yet",
  missing: "Nothing was found",
};

function said(field: Field, value: string | null): string {
  if (value === null) return "Not found";
  if (value === "no law") return "No such law";
  if (field === "effective_date") {
    const day = new Date(`${value}T00:00`);
    return Number.isNaN(day.getTime()) ? value : day.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
  }
  if (value === "none") return field === "threshold" ? "No number" : "None";
  return Number.isFinite(Number(value)) ? Number(value).toLocaleString("en-US") : value;
}

export default function App() {
  const matrix = useTable("matrix");
  const changed = useTable("changes");
  const { canEdit } = useEditable("corrections", { limit: 1 });
  const [picked, setPicked] = useState("Maryland");
  const answers = useMemo(() => rows<Answer>(matrix.data), [matrix.data]);
  const changes = useMemo(() => rows<Change>(changed.data).reverse(), [changed.data]);
  const states = useMemo(() => {
    const by = new Map<string, Record<Field, Answer>>();
    for (const a of answers) by.set(a.state, { ...by.get(a.state), [a.field]: a } as Record<Field, Answer>);
    return by;
  }, [answers]);

  const read = answers.map((a) => a.read_on).filter((d): d is string => d !== null).sort();
  const asOf = read[read.length - 1] ?? "";
  const kind = (state: string) => {
    const date = states.get(state)?.effective_date.value ?? null;
    if (date === null) return "unknown";
    return date === "no law" ? "none" : date > asOf ? "coming" : "force";
  };
  const laws = [...states.keys()]
    .filter((s) => ["force", "coming"].includes(kind(s)))
    .sort((a, b) => (states.get(a)!.effective_date.value! < states.get(b)!.effective_date.value! ? -1 : 1));
  const inForce = laws.filter((s) => kind(s) === "force").length;
  const doubted = answers.filter((a) => !TRUSTED.has(a.status)).length;

  if (matrix.error) return <main className="privacy"><p role="alert">{matrix.error}</p></main>;
  if (!answers.length) return <main className="privacy"><p>{matrix.loading ? "Loading…" : "No answers yet: run the project."}</p></main>;

  return (
    <main className="privacy">
      <header>
        <Site />
        <h1>{inForce} states have a consumer privacy law in force. Here’s where it says so.</h1>
        <p>
          {laws.length > inForce && <>{laws.length - inForce} more have passed one. </>}Models read the web for all {states.size} states on{" "}
          {said("effective_date", asOf)}, and every answer comes with the sentence it rests on.{" "}
          A second model tried to prove each one wrong{doubted === 0 ? ", and could not." : `: ${doubted} of ${answers.length} are in doubt.`}
        </p>
      </header>

      <div className="top">
        <section aria-label="Map">
          <div className="map">
            {TILES.filter(([name]) => states.has(name)).map(([name, code, x, y]) => {
              const doubt = FIELDS.some((f) => !TRUSTED.has(states.get(name)![f].status));
              return (
                <button key={code} className={kind(name)} style={{ gridColumn: x, gridRow: y }} aria-pressed={name === picked} title={name}
                  aria-label={`${name}: ${said("effective_date", states.get(name)!.effective_date.value)}${doubt ? ", in doubt" : ""}`} onClick={() => setPicked(name)}>
                  {code}
                  {doubt && <i aria-hidden="true">?</i>}
                </button>
              );
            })}
          </div>
          <ul className="key">
            <li><i className="force" /> In force</li>
            <li><i className="coming" /> Passed, not yet in force</li>
            <li><i className="none" /> No such law</li>
            {doubted > 0 && <li><b>?</b> An answer in doubt</li>}
          </ul>
        </section>
        <section className="state" aria-label={picked} aria-live="polite">
          <h2>{picked}</h2>
          {FIELDS.map((f) => <Item key={`${picked}/${f}`} answer={states.get(picked)![f]} canEdit={canEdit} />)}
        </section>
      </div>

      <section>
        <h2>What changed</h2>
        {changes.length === 0 ? (
          <p className="muted">Nothing since the first reading. Each refresh compares its answers with the ones before, and what is different shows here.</p>
        ) : (
          <ul className="changes">
            {changes.map((c) => (
              <li key={`${c.seen_on}/${c.state}/${c.field}`}>
                <time>{said("effective_date", c.seen_on)}</time>
                <button onClick={() => setPicked(c.state)}>{c.state}</button>
                <span>{ASKS[c.field]}: <s>{said(c.field, c.before)}</s> → <b>{said(c.field, c.after)}</b></span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section>
        <h2>Every law, by date</h2>
        <div className="scroll">
          <table>
            <thead><tr><th>State</th><th>In force</th><th>Consumers</th><th>Days to cure</th></tr></thead>
            <tbody>
              {laws.map((s) => (
                <tr key={s} aria-selected={s === picked} onClick={() => setPicked(s)}>
                  <th scope="row"><button onClick={() => setPicked(s)}>{s}</button></th>
                  {FIELDS.map((f) => {
                    const a = states.get(s)![f];
                    return <td key={f} title={STATUS[a.status]}>{said(f, a.value)}{!TRUSTED.has(a.status) && <i> ?</i>}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <Made />
      <footer className="muted">Research by language models, not legal advice. Read the statute before you rely on an answer.</footer>
    </main>
  );
}

function Item({ answer: a, canEdit }: { answer: Answer; canEdit: boolean }) {
  const [open, setOpen] = useState(false);
  const corrected = a.status === "corrected";
  return (
    <article className={TRUSTED.has(a.status) ? "" : "doubt"}>
      <h3>{ASKS[a.field]}</h3>
      <p className="value">{said(a.field, a.value)} <span className="status" title={STATUS[a.status]}>{a.status}</span></p>
      {corrected && <p className="muted">The models found: {said(a.field, a.found_value)}.{a.note && ` ${a.note}`}</p>}
      {!TRUSTED.has(a.status) && <p>{STATUS[a.status]}.{a.better_value && ` It says: ${said(a.field, a.better_value)}.`}</p>}
      {a.quote && !corrected && <blockquote>{a.quote}</blockquote>}
      <p className="links">
        {a.url && <a href={a.url} target="_blank" rel="noreferrer">{new URL(a.url).hostname.replace(/^www\./, "")}{a.official && !corrected ? " (official)" : ""}</a>}
        <button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Less" : canEdit ? "Reasoning and corrections" : "Reasoning"}</button>
      </p>
      {open && a.why && <p className="why">{a.why}</p>}
      {open && canEdit && <Correct answer={a} />}
    </article>
  );
}

function Correct({ answer: a }: { answer: Answer }) {
  const table = useEditable("corrections", { find: a.state });
  const [value, setValue] = useState(a.value ?? "");
  const [source, setSource] = useState("");
  const [problem, setProblem] = useState("");
  const row = { state: a.state, field: a.field };
  const save = async () => {
    const done = await table.save(row, { value: value.trim().toLowerCase(), source: source.trim() });
    setProblem(done.ok ? "" : done.conflict ? "Someone else changed this answer first. Look again." : Object.values(done.errors ?? {}).join(" "));
  };
  return (
    <form onSubmit={(e) => (e.preventDefault(), void save())}>
      <label>Correct it<input value={value} onChange={(e) => setValue(e.target.value)} required
        placeholder={a.field === "effective_date" ? "YYYY-MM-DD, or no law" : "A number, none, or no law"} /></label>
      <label>Page that shows it<input type="url" value={source} onChange={(e) => setSource(e.target.value)} placeholder="https://" required /></label>
      <button type="submit" disabled={table.saving}>Save</button>
      {a.status === "corrected" && <button type="button" onClick={() => void table.remove(row)}>Use the models’ answer</button>}
      <p className="muted" role="status">{problem || (table.updating ? "Saved. Updating…" : "It stands over what later runs find.")}</p>
    </form>
  );
}
