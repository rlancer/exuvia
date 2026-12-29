import { useState, type CSSProperties } from "react";
import { rows, useEditable, useTable } from "exuvia";
import "./styles.css";

type Problem = { problem: string; cost: number; corrected: boolean; decision: string | null; note: string | null };

const dollars = (n: number) => "$" + Math.round(n).toLocaleString("en-US");

export default function App() {
  const list = useTable("fix_list");
  const answers = useEditable("decisions");
  const decided = (problem: string) => answers.rows.find((r) => r.key.problem === problem)?.values.decision;
  if (list.error) return <p>{list.error}</p>;
  const all = rows<Problem>(list.data).sort((a, b) => b.cost - a.cost);
  const top = Math.max(1, ...all.map((p) => p.cost));
  const fixing = all.filter((p) => p.decision === "fix");
  const open = all.filter((p) => !p.decision).length;

  return (
    <main>
      <header>
        <h1>{dollars(fixing.reduce((sum, p) => sum + p.cost, 0))}</h1>
        <p>
          a month saved by the {fixing.length} we'll fix · {open} to decide
        </p>
      </header>
      {/* Placed by rank, so that a row whose cost changes slides to its new place. */}
      <section style={{ "--count": all.length } as CSSProperties}>
        {[...all].sort((a, b) => a.problem.localeCompare(b.problem)).map((p) => (
          <div key={p.problem} className={`row ${p.decision ?? "open"}`} style={{ "--rank": all.indexOf(p), "--share": p.cost / top } as CSSProperties}>
            <span className="name">
              {p.problem}
              {p.note ? <small>{p.note}</small> : answers.canEdit && decided(p.problem) === "fix" && <How problem={p.problem} save={(note) => answers.save({ problem: p.problem }, { note })} />}
            </span>
            <span className="track">
              <span className="bar" />
              <span className="cost">{dollars(p.cost)}</span>
            </span>
            {answers.canEdit ? (
              <span className="choose" role="group" aria-label={`What to do about ${p.problem}`}>
                {["fix", "watch", "ignore"].map((d) => (
                  <button key={d} type="button" aria-pressed={decided(p.problem) === d} onClick={() => void answers.save({ problem: p.problem }, { decision: d })}>
                    {d}
                  </button>
                ))}
              </span>
            ) : (
              <span className="tag">{p.decision ?? ""}</span>
            )}
          </div>
        ))}
      </section>
    </main>
  );
}

/** How it will be fixed, asked once somebody decides to. */
function How({ problem, save }: { problem: string; save: (note: string) => void }) {
  const [note, setNote] = useState("");
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (note.trim()) save(note.trim());
      }}
    >
      <input aria-label={`How to fix ${problem}`} placeholder="How?" value={note} onChange={(e) => setNote(e.target.value)} />
    </form>
  );
}
