import { useState, type ReactNode } from "react";
import { rows, useJson, useParams, useQuery, useRefreshing } from "exuvia";
import type { Filing } from "./App";

interface Plan {
  question: string;
  terms: string[];
  sql: string | null;
}

interface Passage {
  passage_id: string;
  company: string;
  ticker: string;
  filed_date: string;
  part: string;
  url: string;
  text: string;
  by_meaning: boolean;
  by_words: boolean;
}

const NOTHING = "select 1 where false";

export function Search({ filings }: { filings: Filing[] }) {
  const [params, setParams] = useParams();
  const asked = String(params.question ?? "");
  const [draft, setDraft] = useState(asked);
  const [ticker, setTicker] = useState("");
  const [since, setSince] = useState(0);

  // The node turns the question into a query; the query runs here, so that
  // changing a filter needs no run and a reader finds only what they may read.
  const plan = useJson<Plan>("search");
  const refreshing = useRefreshing("search");
  const ready = plan.data?.question === asked.trim() ? plan.data : null;
  const filter = (ticker ? ` and ticker = '${ticker}'` : "") + (since ? ` and year >= ${since}` : "");
  const found = useQuery(ready?.sql?.replaceAll("/* filter */", filter) ?? NOTHING);
  const passages = ready?.sql ? rows<Passage>(found.data) : [];
  const waiting = !ready || found.loading;

  const companies = [...new Map(filings.map((f) => [f.ticker, f.company]))].sort((a, b) => a[1].localeCompare(b[1]));
  const years = [...new Set(filings.map((f) => f.year))].sort();

  function ask() {
    if (draft.trim()) void setParams({ ...params, question: draft.trim() });
  }

  return (
    <section>
      {/* Not a form: a view's sandbox does not submit them. */}
      <div role="search" className="ask">
        <input
          type="search"
          aria-label="What to search the filings for"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && ask()}
        />
        <button onClick={ask}>Search</button>
        <select aria-label="Company" value={ticker} onChange={(e) => setTicker(e.target.value)}>
          <option value="">All companies</option>
          {companies.map(([t, name]) => <option key={t} value={t}>{name}</option>)}
        </select>
        <select aria-label="Filed since" value={since} onChange={(e) => setSince(Number(e.target.value))}>
          <option value={0}>Any year</option>
          {years.map((y) => <option key={y} value={y}>Since {y}</option>)}
        </select>
      </div>
      {found.error && <p className="error">{found.error}</p>}
      {!ready && !refreshing && plan.error && <p className="error">{plan.error}</p>}
      {waiting && !found.error && <p className="muted" role="status">Searching…</p>}
      {!waiting && !found.error && passages.length === 0 && <p className="muted">No passage matches. Try other words, or fewer filters.</p>}
      <div className={waiting ? "results old" : "results"}>
        {passages.map((p) => (
          <article key={p.passage_id}>
            <h3>{p.company} <span className="muted">{p.part}, filed {p.filed_date}</span></h3>
            <Text passage={p.text} terms={ready?.terms ?? []} />
            <p className="muted">
              Found by {p.by_meaning && p.by_words ? "meaning and words" : p.by_meaning ? "meaning" : "words"}. <a href={p.url} target="_blank" rel="noreferrer">Read the report</a>
            </p>
          </article>
        ))}
      </div>
    </section>
  );
}

/** A passage with the question's words marked, opened in full on a click when it is long. */
function Text({ passage, terms }: { passage: string; terms: string[] }) {
  const [open, setOpen] = useState(false);
  const long = passage.length > 500;
  const text = long && !open ? `${passage.slice(0, passage.lastIndexOf(" ", 480))}…` : passage;
  return (
    <>
      <p className="passage">{marked(text, terms)}</p>
      {long && <button className="link" onClick={() => setOpen(!open)}>{open ? "Show less" : "Show the whole passage"}</button>}
    </>
  );
}

function marked(text: string, terms: string[]): ReactNode {
  if (!terms.length) return text;
  const words = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|");
  return text.split(new RegExp(`\\b(${words})\\b`, "gi")).map((piece, i) => (i % 2 ? <mark key={i}>{piece}</mark> : piece));
}
