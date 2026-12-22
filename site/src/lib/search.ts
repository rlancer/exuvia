/**
 * The docs search, run in the browser over /docs/search.json. It ranks the
 * way the agent's `docs` tool does (exuvia/docs.py, `search`): the query's
 * words without stop words, each cut to a stem (`copying` and `copies` look
 * for `copy`, matched at the start of a word), and a word few pages use
 * weighs more than one most of them do: in "copy a project", `copy` decides.
 */

export type Entry = { url: string; title: string; group: string; headings: { id: string; text: string; at?: number; lead?: boolean }[]; text: string };

/** A result; `title` and `detail` are HTML, with the matched words marked. `kind` is what it goes to:
 * a page by its title, a place on one, or a page by its text. */
export type Hit = { kind: "page" | "place" | "text"; score: number; url: string; title: string; detail: string };

const STOPWORDS = new Set(
  "a an and are as at be by can do does for from how i in is it me my of on or the this that to we what when where which with you your".split(" "),
);

/** exuvia/docs.py `_stem`: a word without a plural or verb ending; `-ies` and `-ied` end in `y`. */
export function stem(word: string): string {
  for (const end of ["ies", "ied"]) {
    if (word.length - end.length >= 3 && word.endsWith(end)) return word.slice(0, -end.length) + "y";
  }
  for (const end of ["ing", "ed", "es", "s", "e"]) {
    if (word.length - end.length >= 4 && word.endsWith(end)) return word.slice(0, -end.length);
  }
  return word;
}

export function terms(query: string): string[] {
  const words = query.toLowerCase().match(/[\p{L}\p{N}_]+/gu) ?? [];
  return [...new Set(words.filter((w) => w.length > 1 && !STOPWORDS.has(w)).map(stem))];
}

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
/** exuvia/docs.py `_pattern`: a stem of four letters or more that ends in `y`
 * ends in `y` or `i` in the text (`copy` finds `copies`, `sery` finds `series`). */
const stemSource = (t: string) => (t.length >= 4 && t.endsWith("y") ? `${escapeRe(t.slice(0, -1))}[yi]` : escapeRe(t));
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

/** Marks every word that starts with one of the stems. */
function mark(text: string, words: RegExp | null): string {
  if (!words) return esc(text);
  let out = "";
  let last = 0;
  for (const m of text.matchAll(words)) {
    out += `${esc(text.slice(last, m.index))}<mark>${esc(m[0])}</mark>`;
    last = m.index! + m[0].length;
  }
  return out + esc(text.slice(last));
}

export function search(pages: Entry[], query: string, limit = 8): Hit[] {
  const literal = query.trim().toLowerCase();
  const stems = terms(query);
  // Only stop words ("how to"): look for the words as typed.
  const patterns = stems.length
    ? stems.map((t) => new RegExp(`(?<![\\p{L}\\p{N}_])${stemSource(t)}`, "iu"))
    : [new RegExp(`(?<![\\p{L}\\p{N}_])${escapeRe(literal)}`, "iu")];
  const words = stems.length
    ? new RegExp(`(?<![\\p{L}\\p{N}_])(?:${stems.map(stemSource).join("|")})[\\p{L}\\p{N}_]*`, "giu")
    : new RegExp(escapeRe(literal), "gi");
  const weights = patterns.map((p) => {
    const df = pages.filter((page) => p.test(page.text) || p.test(page.title)).length;
    return 0.1 + Math.log((pages.length + 1) / (df + 1));
  });
  const total = weights.reduce((a, b) => a + b, 0);
  // The share of the query's weight a text holds (1: every word is in it).
  const share = (text: string) => patterns.reduce((sum, p, i) => sum + (p.test(text) ? weights[i] : 0), 0) / total;
  // The words as typed, side by side, count a little more.
  const exact = (text: string) => (literal.length > 1 && text.toLowerCase().includes(literal) ? 0.5 : 0);

  // Ties go to the page the words are densest in: the one about them, not a
  // long one naming them.
  const density = (text: string) =>
    patterns.reduce((sum, p, i) => sum + weights[i] * (text.match(new RegExp(p.source, "giu"))?.length ?? 0), 0) / (text.length + 1);

  const hits: (Hit & { density: number })[] = [];
  for (const page of pages) {
    if (share(page.title) === 1) {
      hits.push({ kind: "page", score: 3 + exact(page.title), density: 0, url: page.url, title: mark(page.title, words), detail: esc(page.group) });
    }
    for (const h of page.headings) {
      if (share(h.text) === 1) {
        // A heading before a paragraph's lead-in.
        hits.push({ kind: "place", score: (h.lead ? 1.6 : 2) + exact(h.text), density: 0, url: `${page.url}#${h.id}`, title: mark(h.text, words), detail: esc(page.title) });
      }
    }
    // The text counts when it holds the words that decide: most of the query's
    // weight, not only a word every page uses.
    const s = share(page.text);
    if (s >= 0.5) {
      const found = snippet(page.text, patterns, weights);
      // The passage's own place on the page, unless that is listed already.
      const place = page.headings.findLast((h) => h.at !== undefined && h.at <= found.at);
      const link = place ? `${page.url}#${place.id}` : page.url;
      if (hits.some((h) => h.url === link)) continue;
      hits.push({
        kind: "text",
        score: s + exact(page.text),
        density: density(page.text),
        url: link,
        title: esc(place ? `${page.title}: ${place.text}` : page.title),
        detail: mark(found.text, words),
      });
    }
  }
  return hits
    .sort((a, b) => b.score - a.score || b.density - a.density)
    .slice(0, limit)
    .map(({ density: _, ...hit }) => hit);
}

/** About 100 characters around the place where the most of the query's weight is close together. */
function snippet(text: string, patterns: RegExp[], weights: number[]): { at: number; text: string } {
  const near = 80;
  let best = { at: 0, score: -1 };
  patterns.forEach((p, i) => {
    const all = new RegExp(p.source, "giu");
    let n = 0;
    for (const m of text.matchAll(all)) {
      if (++n > 50) break;
      const around = text.slice(Math.max(0, m.index! - near), m.index! + near);
      const score = weights[i] + patterns.reduce((sum, q, j) => sum + (j !== i && q.test(around) ? weights[j] : 0), 0);
      if (score > best.score) best = { at: m.index!, score };
    }
  });
  const from = Math.max(0, best.at - 40);
  return { at: best.at, text: (from ? "…" : "") + text.slice(from, best.at + 60).trim() + "…" };
}
