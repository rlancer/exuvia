import { useMemo, useState, type CSSProperties } from "react";
import { rows, useTable } from "exuvia";
import { Search } from "./Search";
import { Film, IN_WORKBENCH, Site, SOURCE, WORKBENCH } from "./Exuvia";
import "./styles.css";

interface Filing {
  ticker: string;
  company: string;
  sector: string;
  year: number;
  filed_date: string;
  url: string;
}

interface Trend {
  theme: string;
  year: number;
  companies: number;
  companies_filed: number;
}

interface Mention {
  ticker: string;
  year: number;
  theme: string;
  weight: number;
  summary: string;
  quote: string;
}

const SAID = ["Not mentioned", "Mentioned in passing", "Discussed as a real risk", "Has a risk section of its own"];

export default function App() {
  const list = useTable("reports_read");
  const trend = useTable("theme_trends");
  const said = useTable("theme_mentions");
  const filings = useMemo(() => rows<Filing>(list.data), [list.data]);
  const trends = useMemo(() => rows<Trend>(trend.data), [trend.data]);
  const mentions = useMemo(() => rows<Mention>(said.data), [said.data]);
  const error = list.error ?? trend.error ?? said.error;
  const ready = filings.length > 0 && trends.length > 0 && mentions.length > 0;
  const companies = new Set(filings.map((f) => f.ticker)).size;

  return (
    <main className="worries">
      <Site />
      <header>
        <h1>What could go wrong</h1>
        <p>
          Once a year, U.S. companies must tell investors what could hurt them. Here is what {companies || "24"} of the
          biggest have written since 2021, in their own words.
        </p>
      </header>
      {error && <p className="error">{error}</p>}
      {ready && <Themes filings={filings} trends={trends} mentions={mentions} />}
      {ready && <Search />}
      <footer id="made">
        <h2>How it was made</h2>
        <Film id="U6KtvDqFpbA" title="Watch how it was made" length="2:49" />
        <p>
          The reports are 10-K filings from the SEC, {filings.length || "144"} of them. A language model read the risk
          factors in each one, sorted them into twelve themes and picked a sentence for each. Code then checked that the
          sentence is in the report word for word, and dropped the ones that were not.
        </p>
        <p>
          The choice of theme is the model’s judgment. Two readings of the same reports agreed on 96% of the squares, so
          a change of one or two companies between years may be nothing. A year here is the year a report was filed.
          This is not investment advice.
        </p>
        <p>
          It is an exuvia project: Python and SQL files in one graph. Every Monday a free GitHub Action runs them and publishes the page as static
          files, with no server. The search above runs in your browser.
        </p>
        <p className="links">
          {!IN_WORKBENCH && <a href={WORKBENCH}>Open the workbench</a>}
          <a href="https://exuvia.run/docs/document-search/">Search your own documents</a>
          <a href="https://exuvia.run/docs/partitioned-nodes/">Fetch only what is new</a>
          <a href="https://exuvia.run/docs/deploy-free/">Publish one like it</a>
          <a href={SOURCE}>Read the source</a>
          <a href="https://www.sec.gov/search-filings">SEC filings</a>
        </p>
      </footer>
    </main>
  );
}

function Themes({ filings, trends, mentions }: { filings: Filing[]; trends: Trend[]; mentions: Mention[] }) {
  const years = useMemo(() => [...new Set(trends.map((t) => t.year))].sort(), [trends]);
  const [first, last] = [years[0], years[years.length - 1]];
  const count = useMemo(() => new Map(trends.map((t) => [`${t.theme}/${t.year}`, t])), [trends]);
  const at = useMemo(() => new Map(mentions.map((m) => [`${m.theme}/${m.ticker}/${m.year}`, m])), [mentions]);
  const filed = useMemo(() => new Map(filings.map((f) => [`${f.ticker}/${f.year}`, f])), [filings]);
  const share = (theme: string, year: number) => {
    const t = count.get(`${theme}/${year}`);
    return t ? t.companies / t.companies_filed : 0;
  };
  const themes = useMemo(
    () => [...new Set(trends.map((t) => t.theme))].sort((a, b) => share(b, last) - share(b, first) - (share(a, last) - share(a, first))),
    [trends],
  );
  const sectors = useMemo(() => {
    const names = new Map(filings.map((f) => [f.ticker, f]));
    return [...new Set(filings.map((f) => f.sector))].sort().map((sector) => ({
      sector,
      companies: [...names.values()].filter((f) => f.sector === sector).sort((a, b) => a.company.localeCompare(b.company)),
    }));
  }, [filings]);

  const [theme, setTheme] = useState(themes[0]);
  const [picked, setPicked] = useState<{ ticker: string; year: number } | null>(null);
  // Until someone picks a square: the newest report of the first company with a section about it.
  const cell = picked ?? firstOf(theme);

  function firstOf(name: string) {
    const best = sectors.flatMap((s) => s.companies).map((c) => at.get(`${name}/${c.ticker}/${last}`)).filter((m) => m !== undefined);
    const top = best.sort((a, b) => b.weight - a.weight)[0];
    return { ticker: top?.ticker ?? sectors[0].companies[0].ticker, year: last };
  }

  const now = count.get(`${theme}/${last}`);
  const then = count.get(`${theme}/${first}`);
  const filing = filed.get(`${cell.ticker}/${cell.year}`);
  const mention = at.get(`${theme}/${cell.ticker}/${cell.year}`);

  return (
    <section className="board">
      <div className="themes" role="radiogroup" aria-label="Theme">
        <h2>Twelve worries</h2>
        <p className="muted">Share of companies by year, the biggest rise first</p>
        {themes.map((name) => (
          <button key={name} role="radio" aria-checked={name === theme} onClick={() => (setTheme(name), setPicked(null))}>
            <span>{name}</span>
            <span className="bars" aria-hidden="true">
              {years.map((y) => <i key={y} style={{ "--h": share(name, y) } as CSSProperties} />)}
            </span>
            <b>{Math.round(share(name, last) * 100)}%</b>
          </button>
        ))}
      </div>

      <div className="reading">
      <div className="grid">
        <h2>{theme}</h2>
        <p className="muted">
          A real risk for {now?.companies} of {now?.companies_filed} companies in {last}, and {then?.companies} in {first}
        </p>
        <table>
          <thead>
            <tr>
              <td />
              {years.map((y) => <th key={y} scope="col"><span className="century">20</span>{String(y).slice(2)}</th>)}
            </tr>
          </thead>
          {sectors.map((s) => (
            <tbody key={s.sector}>
              <tr><th colSpan={years.length + 1} scope="colgroup" className="sector">{s.sector}</th></tr>
              {s.companies.map((c) => (
                <tr key={c.ticker}>
                  <th scope="row">{c.company}</th>
                  {years.map((y) => {
                    if (!filed.has(`${c.ticker}/${y}`)) return <td key={y} />;
                    const weight = at.get(`${theme}/${c.ticker}/${y}`)?.weight ?? 0;
                    return (
                      <td key={y}>
                        <button
                          className={`w${weight}`}
                          aria-pressed={cell.ticker === c.ticker && cell.year === y}
                          aria-label={`${c.company}, ${y}: ${SAID[weight]}`}
                          title={`${c.company}, ${y}: ${SAID[weight].toLowerCase()}`}
                          onClick={() => setPicked({ ticker: c.ticker, year: y })}
                        />
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          ))}
        </table>
        <ul className="key">
          {[3, 2, 1, 0].map((w) => <li key={w}><i className={`w${w}`} />{SAID[w]}</li>)}
        </ul>
      </div>

      <div className="sheet" aria-live="polite">
        {filing && (
          <article>
            <p className="where">{filing.company}<br />Annual report, filed {day(filing.filed_date)}</p>
            {mention ? (
              <>
                <blockquote><mark>{mention.quote}</mark></blockquote>
                <p>{mention.summary}</p>
              </>
            ) : (
              <p className="none">The risk factors in this report say nothing about {theme.toLowerCase().replace("china", "China")}.</p>
            )}
            <a href={filing.url} target="_blank" rel="noreferrer">Read the report at sec.gov</a>
          </article>
        )}
      </div>
      </div>
    </section>
  );
}

export function day(date: string): string {
  return new Date(`${date.slice(0, 10)}T12:00:00`).toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" });
}
