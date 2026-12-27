import { useDeferredValue, useMemo, useState } from "react";
import type { Suspect } from "./data";
import { count, dateOf, some } from "./data";

const PAGE = 100;

/** The projects that are suspected malware. They are named and never linked to: a name here is only ever text. */
export function Suspects({ all }: { all: Suspect[] | null }) {
  const [q, setQ] = useState("");
  const late = useDeferredValue(q);
  const [shown, setShown] = useState(PAGE);
  const found = useMemo(() => {
    const words = late.toLowerCase().split(/\s+/).filter(Boolean);
    return (all ?? []).filter((s) => words.every((w) => s.repo.toLowerCase().includes(w)));
  }, [all, late]);
  return (
    <section className="suspects">
      <h1>Suspected malware</h1>
      <p>
        These pages reference a domain reported for malware. The reference can be visible or encoded. We withheld names for weaker signals, so this list is smaller than the total flagged. We ran no project code. Flags can be wrong. Do not install flagged projects.
      </p>
      <p>
        Is one of them yours, and honest? <a href="https://github.com/rlancer/exuvia/issues/new?title=Slopdex%3A%20wrongly%20suspected">Tell us</a>.
      </p>
      <label className="find">
        <span>Check a name</span>
        <input
          type="search"
          value={q}
          placeholder="owner/name, or part of it"
          onChange={(e) => {
            setQ(e.target.value);
            setShown(PAGE);
          }}
        />
      </label>
      <p className="found" aria-live="polite">
        {!all ? "Loading…" : found.length ? some(found.length, "project") : "Not on this list. That does not make it safe."}
      </p>
      {found.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Project</th>
              <th>Stars</th>
              <th>Created</th>
              <th>Why</th>
            </tr>
          </thead>
          <tbody>
            {found.slice(0, shown).map((s) => (
              <tr key={s.repo}>
                <td>{s.repo}</td>
                <td>{count(s.stars)}</td>
                <td>{dateOf(s.created)}</td>
                <td>{s.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {shown < found.length && (
        <button className="button" onClick={() => setShown(shown + PAGE * 5)}>
          Show more
        </button>
      )}
    </section>
  );
}
