import { useMemo, useState, type ReactNode } from "react";
import { rows, useTable } from "exuvia";
import { day } from "./App";

interface Passage {
  passage_id: string;
  company: string;
  filed_date: string;
  url: string;
  text: string;
}

const TRY = ["rare earths", "ransomware", "weight loss medicines", "data center power", "tariffs on suppliers"];
const COMMON = new Set("a an and are as at be by can could for from have how in is it its may of on or our that the their they this to us was we what which who will with".split(" "));

/** Words to compare by: lower case, no plural s. */
const words = (text: string) => (text.toLowerCase().match(/[a-z0-9]+/g) ?? []).map(root);
const root = (w: string) => (w.length > 3 && w.endsWith("ies") ? w.slice(0, -3) + "y" : w.length > 3 && w.endsWith("s") && !w.endsWith("ss") ? w.slice(0, -1) : w);

/** Search of the newest reports, by words, in the browser: BM25 over some 1,600 passages. */
export function Search() {
  const newest = useTable("newest_reports");
  const [query, setQuery] = useState(TRY[0]);
  const index = useMemo(() => {
    const passages = rows<Passage>(newest.data).map((p) => {
      const list = words(p.text);
      const counts = new Map<string, number>();
      for (const w of list) counts.set(w, (counts.get(w) ?? 0) + 1);
      return { ...p, counts, length: list.length };
    });
    const holding = new Map<string, number>();
    for (const p of passages) for (const w of p.counts.keys()) holding.set(w, (holding.get(w) ?? 0) + 1);
    return { passages, holding, mean: passages.reduce((sum, p) => sum + p.length, 0) / (passages.length || 1) };
  }, [newest.data]);

  const terms = useMemo(() => [...new Set(words(query))].filter((w) => !COMMON.has(w)), [query]);
  const found = useMemo(() => {
    const n = index.passages.length;
    const scored = index.passages.map((p) => {
      let [score, hits] = [0, 0];
      for (const t of terms) {
        const tf = p.counts.get(t);
        if (!tf) continue;
        const held = index.holding.get(t)!;
        hits += 1;
        score += Math.log(1 + (n - held + 0.5) / (held + 0.5)) * ((tf * 2.2) / (tf + 1.2 * (0.25 + (0.75 * p.length) / index.mean)));
      }
      // Passages with every word come before those with some of them.
      return { p, score: score * (hits / (terms.length || 1)) ** 2 };
    });
    return scored.filter((s) => s.score > 0).sort((a, b) => b.score - a.score);
  }, [index, terms]);

  const shown = found.slice(0, 8);
  const companies = new Set(found.map((f) => f.p.company)).size;
  return (
    <section className="search">
      <h2>Search the newest reports</h2>
      <p className="muted">The risk factors in each company’s latest filing. Any words will do.</p>
      <input type="search" aria-label="Words to search for" value={query} onChange={(e) => setQuery(e.target.value)} />
      <p className="try">
        {TRY.map((t) => <button key={t} aria-pressed={t === query} onClick={() => setQuery(t)}>{t}</button>)}
      </p>
      {newest.error && <p className="error">{newest.error}</p>}
      {index.passages.length > 0 && terms.length > 0 && (
        <p className="muted" role="status">
          {found.length === 0 ? "No report uses these words." : `${found.length.toLocaleString("en-US")} passages from ${companies} ${companies === 1 ? "company" : "companies"}`}
        </p>
      )}
      <div className="results">
        {shown.map(({ p }) => (
          <article key={p.passage_id}>
            <p className="where">{p.company}, filed {day(p.filed_date)}</p>
            <p>{marked(around(p.text, terms), terms)}</p>
            <a href={p.url} target="_blank" rel="noreferrer">Read the report at sec.gov</a>
          </article>
        ))}
      </div>
    </section>
  );
}

/** The part of a passage, about 420 characters, that holds most of the words. */
function around(text: string, terms: string[]): string {
  if (text.length < 460) return text;
  const hits = [...text.matchAll(/[A-Za-z0-9]+/g)].filter((m) => terms.includes(root(m[0].toLowerCase())));
  let [best, start] = [0, 0];
  for (const h of hits) {
    const inside = hits.filter((o) => o.index >= h.index && o.index < h.index + 340);
    const score = new Set(inside.map((o) => root(o[0].toLowerCase()))).size * 10 + inside.length;
    if (score > best) [best, start] = [score, h.index];
  }
  let from = Math.max(0, start - 80);
  if (from > 0) from = text.indexOf(" ", from) + 1;
  let to = Math.min(text.length, from + 420);
  if (to < text.length) to = text.lastIndexOf(" ", to);
  return `${from > 0 ? "… " : ""}${text.slice(from, to)}${to < text.length ? " …" : ""}`;
}

function marked(text: string, terms: string[]): ReactNode {
  return text.split(/([A-Za-z0-9]+)/).map((piece, n) => (n % 2 && terms.includes(root(piece.toLowerCase())) ? <mark key={n}>{piece}</mark> : piece));
}
