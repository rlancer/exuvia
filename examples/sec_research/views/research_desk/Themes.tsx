import { useState } from "react";
import { rows, useTable } from "exuvia";

interface Trend {
  theme: string;
  year: number;
  companies_filed: number;
  companies: number;
  companies_own_risk: number;
  share: number;
}

interface Mention {
  theme: string;
  year: number;
  ticker: string;
  company: string;
  filed_date: string;
  accession: string;
  weight: number;
  summary: string;
  quote: string;
  url: string;
}

interface Topic {
  topic: string;
  companies: number;
  first_year: number;
  last_year: number;
  tickers: string[];
  latest_quote: string;
}

const pct = (x: number) => `${Math.round(x * 100)}%`;

export function Themes() {
  const trends = useTable("theme_trends");
  const mentions = useTable("theme_mentions");
  const topics = useTable("new_topics");
  const [picked, setPicked] = useState<{ theme: string; year: number } | null>(null);

  const cells = rows<Trend>(trends.data);
  const years = [...new Set(cells.map((c) => c.year))].sort();
  const [first, last] = [years[0], years[years.length - 1]];
  const at = new Map(cells.map((c) => [`${c.theme}/${c.year}`, c]));
  const change = (theme: string) => (at.get(`${theme}/${last}`)?.share ?? 0) - (at.get(`${theme}/${first}`)?.share ?? 0);
  const themes = [...new Set(cells.map((c) => c.theme))].sort((a, b) => change(b) - change(a));
  const shown = picked ?? (themes.length ? { theme: themes[0], year: last } : null);
  const error = trends.error ?? mentions.error ?? topics.error;

  return (
    <>
      {error && <p className="error">{error}</p>}
      <div className="columns">
        <section>
          <h2>Share of companies whose risk factors discuss each theme</h2>
          <p className="muted">By the year the report was filed. Pick a cell to read what the companies said.</p>
          <div className="scroll">
            <table className="heat">
              <thead>
                <tr>
                  <th scope="col">Theme</th>
                  {years.map((y) => <th scope="col" key={y}>{y}</th>)}
                  <th scope="col">Since {first}</th>
                </tr>
              </thead>
              <tbody>
                {themes.map((theme) => (
                  <tr key={theme}>
                    <th scope="row">{theme}</th>
                    {years.map((year) => {
                      const c = at.get(`${theme}/${year}`);
                      if (!c) return <td key={year} />;
                      const on = shown?.theme === theme && shown.year === year;
                      return (
                        <td key={year}>
                          <button
                            className={c.share > 0.9 ? "cell deep" : "cell"}
                            style={{ "--share": pct(c.share) } as React.CSSProperties}
                            aria-pressed={on}
                            title={`${theme}, ${year}: ${c.companies} of ${c.companies_filed} companies, ${c.companies_own_risk} with a risk factor of their own about it`}
                            onClick={() => setPicked({ theme, year })}
                          >
                            {pct(c.share)}
                          </button>
                        </td>
                      );
                    })}
                    <td className="change">{signed(change(theme))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <NewTopics topics={rows<Topic>(topics.data)} />
        </section>
        {shown && <Said {...shown} mentions={rows<Mention>(mentions.data)} />}
      </div>
    </>
  );
}

function signed(change: number): string {
  const points = Math.round(change * 100);
  return points === 0 ? "no change" : `${points > 0 ? "+" : "−"}${Math.abs(points)} pts`;
}

/** What each company said about a theme in a year, those that did not discuss it the year before first. */
function Said({ theme, year, mentions }: { theme: string; year: number; mentions: Mention[] }) {
  const about = mentions.filter((m) => m.theme === theme && m.weight >= 2);
  const before = new Set(about.filter((m) => m.year === year - 1).map((m) => m.ticker));
  const anyBefore = mentions.some((m) => m.year === year - 1);
  const isNew = (m: Mention) => anyBefore && !before.has(m.ticker);
  const said = about
    .filter((m) => m.year === year)
    .sort((a, b) => Number(isNew(b)) - Number(isNew(a)) || b.weight - a.weight || a.company.localeCompare(b.company));
  return (
    <section className="said">
      <h2>{theme}, {year}</h2>
      {said.length === 0 && <p className="muted">No company discussed it.</p>}
      {said.map((m) => (
        <article key={m.accession}>
          <h3>
            {m.company}
            {isNew(m) && <span className="new">A mention at most in {year - 1}</span>}
          </h3>
          <p>{m.summary}</p>
          <blockquote>{m.quote}</blockquote>
          <p className="muted">Filed {m.filed_date}. <a href={m.url} target="_blank" rel="noreferrer">Read the report</a></p>
        </article>
      ))}
    </section>
  );
}

function NewTopics({ topics }: { topics: Topic[] }) {
  const shared = topics.filter((t) => t.companies > 1).slice(0, 12);
  if (!shared.length) return null;
  return (
    <>
      <h2>Raised by several companies, and in no theme yet</h2>
      <p className="muted">Candidates for the theme list, in data/themes.csv.</p>
      <ul className="topics">
        {shared.map((t) => (
          <li key={t.topic} title={t.latest_quote}>
            <span>{t.topic}</span>
            <span className="muted">{[...t.tickers].join(", ")}</span>
          </li>
        ))}
      </ul>
    </>
  );
}
