import { useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import type { Ask, Sort, Specimen } from "./data";
import { ALL, SORTS, count, dateOf, firstRelease, monthOf, search, some, tally } from "./data";

const PAGE = 48;

export function Slopdex({ all, ask, onAsk }: { all: Specimen[] | null; ask: Ask; onAsk: (ask: Ask) => void }) {
  const late = useDeferredValue(ask);
  const found = useMemo(() => (all ? search(all, late) : []), [all, late]);
  const options = useMemo(
    () =>
      all && {
        language: tally(all, (p) => [p.language]),
        agent: tally(all, (p) => p.agents.split(", ")),
        month: tally(all, (p) => [p.created.slice(0, 7)]).sort((a, b) => b[0].localeCompare(a[0])),
      },
    [all],
  );
  const [shown, setShown] = useState(PAGE);
  const [picked, setPicked] = useState<Specimen | null>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => setShown(PAGE), [late]);
  useEffect(() => {
    if (!end.current) return;
    const seen = new IntersectionObserver((e) => e[0].isIntersecting && setShown((n) => n + PAGE), { rootMargin: "900px" });
    seen.observe(end.current);
    return () => seen.disconnect();
  }, [found, shown]);

  const set = (part: Partial<Ask>) => onAsk({ ...ask, ...part });
  const surprise = () => setPicked(found[Math.floor(Math.random() * found.length)]);
  const narrowed = Object.keys(ALL).some((k) => k !== "sort" && ask[k as keyof Ask]);
  const pick = (key: "language" | "agent" | "month", label: string, any: string) => (
    <label>
      <span>{label}</span>
      <select value={ask[key]} onChange={(e) => set({ [key]: e.target.value })}>
        <option value="">{any}</option>
        {options?.[key].map(([value, n]) => (
          <option key={value} value={value}>
            {key === "month" ? monthOf(value) : value} ({count(n)})
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <section className="slopdex">
      <div className="top">
        <h1>The Slopdex</h1>
        <p>Projects with 50 stars or more, created since 2025, whose commits mostly carry an AI agent’s mark.</p>
      </div>
      <form className="filters" role="search" onSubmit={(e) => e.preventDefault()}>
        <label className="find">
          <span>Search</span>
          <input type="search" value={ask.q} placeholder="A name, or what it does" onChange={(e) => set({ q: e.target.value })} />
        </label>
        {pick("language", "Language", "Any language")}
        {pick("agent", "Agent", "Any agent")}
        {pick("month", "Created", "Any month")}
        <label>
          <span>Label</span>
          <select value={ask.label} onChange={(e) => set({ label: e.target.value })}>
            <option value="">Both labels</option>
            <option value="built">AI-built</option>
            <option value="heavy">AI-heavy</option>
          </select>
        </label>
        <label>
          <span>Sort by</span>
          <select value={ask.sort} onChange={(e) => set({ sort: e.target.value as Sort })}>
            {Object.entries(SORTS).map(([key, s]) => (
              <option key={key} value={key}>
                {s.label}
              </option>
            ))}
          </select>
        </label>
      </form>
      <div className="tally">
        <p aria-live="polite">{all ? some(found.length, "specimen") : "Rounding them up…"}</p>
        {narrowed && (
          <button className="plain" onClick={() => onAsk({ ...ALL, sort: ask.sort })}>
            Clear filters
          </button>
        )}
        <button className="button dark" onClick={surprise} disabled={!found.length}>
          Surprise me
        </button>
      </div>
      {all && !found.length && <p className="none">No sightings. It may be hiding, or it may have fewer than 50 stars.</p>}
      <ul className="cards">
        {found.slice(0, shown).map((p) => (
          <li key={p.repo}>
            <Card p={p} />
          </li>
        ))}
      </ul>
      {shown < found.length && <div ref={end} className="end" />}
      {picked && <Encounter p={picked} onNext={surprise} onClose={() => setPicked(null)} />}
    </section>
  );
}

/** One project. Its name and description are a stranger's words, and only ever text. */
function Card({ p }: { p: Specimen }) {
  const [owner, name] = p.repo.split("/");
  return (
    <article className="card">
      <header>
        <h3>
          <a href={`https://github.com/${p.repo}`} target="_blank" rel="noopener noreferrer">
            <small>{owner}/</small>
            {name}
          </a>
        </h3>
        <p className="stars">
          <b>{count(p.stars)}</b> {p.stars === 1 ? "star" : "stars"}
        </p>
      </header>
      <p className="about" dir="auto">
        {p.about || <em>No description. It keeps to itself.</em>}
      </p>
      <div className="tracks">
        <p>
          <b>{p.built ? "AI-built" : "AI-heavy"}</b> Tracks of {p.agents.replace(/, ([^,]*)$/, " and $1")} on {p.marked_pct}% of recent commits
        </p>
        <span className="meter" aria-hidden="true">
          <i className={p.built ? "built" : "heavy"} style={{ width: `${p.marked_pct}%` }} />
        </span>
      </div>
      <dl>
        <div>
          <dt>Born</dt>
          <dd>{dateOf(p.created)}</dd>
        </div>
        <div>
          <dt>First month</dt>
          <dd>{some(p.first_month, "commit")}</dd>
        </div>
        <div>
          <dt>First release</dt>
          <dd>{p.days_to_release === null ? "None seen" : firstRelease(p.days_to_release)}</dd>
        </div>
        <div>
          <dt>Written in</dt>
          <dd>{p.language || "No code language"}</dd>
        </div>
      </dl>
    </article>
  );
}

function Encounter({ p, onNext, onClose }: { p: Specimen; onNext: () => void; onClose: () => void }) {
  const box = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!box.current?.open) box.current?.showModal();
  }, []);
  return (
    <dialog ref={box} className="encounter" aria-label="A project at random" onClose={onClose} onClick={(e) => e.target === box.current && box.current?.close()}>
      <div className="inside">
        <h2>One has wandered into view</h2>
        <Card p={p} />
        <p className="buttons">
          <button className="button dark" onClick={onNext}>
            Another one
          </button>
          <button className="button" onClick={() => box.current?.close()}>
            Leave it in peace
          </button>
        </p>
      </div>
    </dialog>
  );
}
