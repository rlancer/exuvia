import { useCallback, useEffect, useMemo, useState } from "react";
import { rows, useQuery, useTable } from "exuvia";
import type { Ask, Month, Pace, Specimen } from "./data";
import { ALL, fromHash, toHash } from "./data";
import { Snout } from "./Pig";
import { Report } from "./Report";
import { Slopdex } from "./Slopdex";
import "./styles.css";

const SOURCE = "https://github.com/rlancer/exuvia/tree/main/examples/slopdex";
const OPT_OUT = "https://github.com/rlancer/exuvia/issues/new?title=Slopdex%3A%20leave%20out%20owner%2Fname";

export default function App() {
  const monthsQ = useQuery(`select month, ai_built, ai_heavy, how_many, read_on from arrivals order by month`);
  const paceQ = useQuery(`select year, through_month, how_many, over_100_commits_pct, released_pct, over_1000_commits from first_month order by year`);
  const specimensQ = useTable("specimens");
  const months = useMemo(() => (monthsQ.data ? rows<Month>(monthsQ.data) : null), [monthsQ.data]);
  const pace = useMemo(() => (paceQ.data ? rows<Pace>(paceQ.data) : null), [paceQ.data]);
  const all = useMemo(() => (specimensQ.data ? rows<Specimen>(specimensQ.data) : null), [specimensQ.data]);
  const failed = monthsQ.error || paceQ.error || specimensQ.error;

  // The catalogue is open when there is something it is asked for.
  const [ask, setAsk] = useState<Ask | null>(() => (typeof location === "undefined" ? null : fromHash(location.hash)));
  useEffect(() => {
    const moved = () => setAsk(fromHash(location.hash));
    addEventListener("hashchange", moved);
    addEventListener("popstate", moved);
    return () => {
      removeEventListener("hashchange", moved);
      removeEventListener("popstate", moved);
    };
  }, []);
  const go = useCallback((next: Ask | null, step: "pushState" | "replaceState") => {
    setAsk(next);
    try {
      history[step](null, "", next ? toHash(next) : location.pathname + location.search);
    } catch {
      /* no address in the workbench's sandbox */
    }
  }, []);
  const turnTo = (next: Ask | null) => {
    go(next, "pushState");
    scrollTo(0, 0);
  };

  return (
    <main className="slop">
      <nav>
        <button className="name" onClick={() => turnTo(null)}>
          <Snout /> Slopdex
        </button>
        <span>
          <button aria-current={!ask ? "page" : undefined} onClick={() => turnTo(null)}>
            This Year in Slop
          </button>
          <button aria-current={ask ? "page" : undefined} onClick={() => turnTo(ALL)}>
            Browse
          </button>
        </span>
      </nav>
      {failed ? (
        <p className="failed">The data did not load. Reload the page to try again.</p>
      ) : ask ? (
        <Slopdex all={all} ask={ask} onAsk={(next) => go(next, "replaceState")} />
      ) : months && pace?.length === 2 ? (
        <Report months={months} pace={pace} onBrowse={() => turnTo(ALL)} />
      ) : (
        <p className="failed">Quiet, please…</p>
      )}
      <footer>
        <p>
          A mark is what an agent leaves on a commit: its own account, a line that names it, or a note in the message. We read the newest 100 commits of each project. A mark says an agent took part, not that no person did. Many agents never leave one, so no mark says nothing.
        </p>
        <p>The joke is on the word. Nobody’s project is scored here, and yours can be left out if you ask.</p>
        <p className="links">
          <a href={OPT_OUT}>Leave my project out</a>
          <a href={SOURCE}>How it is made</a>
          <a href="https://github.com/rlancer/exuvia/releases/tag/slopdex-data">Get the data</a>
          <a href="https://exuvia.run/">Made with exuvia</a>
        </p>
      </footer>
    </main>
  );
}
