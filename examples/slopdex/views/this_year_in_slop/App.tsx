import { useEffect, useMemo, useState } from "react";
import { rows, useQuery, useTable } from "exuvia";
import type { Ask, Fakes, FastStart, Month, Pace, Racer, Recompiled, Shift, Specimen, Suspect } from "./data";
import { ALL, count, fromHash, toHash } from "./data";
import { Made, Site, SOURCE } from "./Exuvia";
import { Snout } from "./Pig";
import type { Facts } from "./Report";
import { Report } from "./Report";
import { Slopdex } from "./Slopdex";
import { Suspects } from "./Suspects";
import "./styles.css";

const OPT_OUT = "https://github.com/rlancer/exuvia/issues/new?title=Slopdex%3A%20leave%20out%20owner%2Fname";

/** The report, the suspects, or the catalogue as it is asked for. */
type Page = "report" | "suspects" | Ask;
const pageOf = (hash: string): Page => (hash === "#suspects" ? "suspects" : (fromHash(hash) ?? "report"));

export default function App() {
  const monthsQ = useQuery(`select month, ai_built, ai_heavy, how_many, read_on from arrivals order by month`);
  const paceQ = useQuery(`select year, through_month, how_many, over_100_commits_pct, released_pct, over_1000_commits from first_month order by year`);
  const racersQ = useQuery(`select repo, built, totals, first_day, last_day from star_race`);
  const startsQ = useQuery(`select year, reached_1000, within_a_week from fast_starts where year in (2025, 2026) order by year`);
  const gamesQ = useQuery(`select month, how_many, marked from recompiled order by month`);
  const shiftsQ = useQuery(`select language, pct_2025, pct_2026 from language_shift order by pct_2026 desc, language`);
  const fakesQ = useQuery(`select month, how_many, suspects, how_many_100, suspects_100, suspects_all, without_forks from fakes`);
  const specimensQ = useTable("specimens");
  const suspectsQ = useTable("suspect_list");
  const facts = useMemo<Facts | null>(
    () =>
      monthsQ.data && paceQ.data && racersQ.data && startsQ.data && gamesQ.data && shiftsQ.data && fakesQ.data
        ? {
            months: rows<Month>(monthsQ.data),
            pace: rows<Pace>(paceQ.data),
            racers: rows<Racer>(racersQ.data),
            starts: rows<FastStart>(startsQ.data),
            games: rows<Recompiled>(gamesQ.data),
            shifts: rows<Shift>(shiftsQ.data),
            fakes: rows<Fakes>(fakesQ.data)[0],
          }
        : null,
    [monthsQ.data, paceQ.data, racersQ.data, startsQ.data, gamesQ.data, shiftsQ.data, fakesQ.data],
  );
  const all = useMemo(() => (specimensQ.data ? rows<Specimen>(specimensQ.data) : null), [specimensQ.data]);
  const suspects = useMemo(() => (suspectsQ.data ? rows<Suspect>(suspectsQ.data) : null), [suspectsQ.data]);
  const failed = [monthsQ, paceQ, racersQ, startsQ, gamesQ, shiftsQ, fakesQ, specimensQ, suspectsQ].some((q) => q.error);

  const [page, setPage] = useState<Page>(() => pageOf(typeof location === "undefined" ? "" : location.hash));
  useEffect(() => {
    const moved = () => setPage(pageOf(location.hash));
    addEventListener("hashchange", moved);
    addEventListener("popstate", moved);
    return () => {
      removeEventListener("hashchange", moved);
      removeEventListener("popstate", moved);
    };
  }, []);
  const go = (next: Page, step: "pushState" | "replaceState") => {
    setPage(next);
    try {
      history[step](null, "", next === "report" ? location.pathname + location.search : next === "suspects" ? "#suspects" : toHash(next));
    } catch {
      /* no address in the workbench's sandbox */
    }
  };
  const turnTo = (next: Page) => {
    go(next, "pushState");
    scrollTo({ top: 0, behavior: "instant" });
  };
  // It is at the end of the report, which may have to be turned to first.
  const toMade = () => {
    if (page !== "report") turnTo("report");
    requestAnimationFrame(() => requestAnimationFrame(() => document.getElementById("made")?.scrollIntoView()));
  };
  const browsing = typeof page === "object";

  return (
    <main className="slop">
      <Site onMade={toMade} />
      <nav>
        <button className="name" onClick={() => turnTo("report")}>
          <Snout /> Slopdex
        </button>
        <span>
          <button aria-current={page === "report" ? "page" : undefined} onClick={() => turnTo("report")}>
            This Year in Slop
          </button>
          <button aria-current={browsing ? "page" : undefined} onClick={() => turnTo(ALL)}>
            Browse
          </button>
        </span>
      </nav>
      {failed ? (
        <p className="failed">The data did not load. Reload the page to try again.</p>
      ) : browsing ? (
        <Slopdex all={all} ask={page} onAsk={(next) => go(next, "replaceState")} />
      ) : page === "suspects" ? (
        <Suspects all={suspects} />
      ) : facts ? (
        <>
          <Report facts={facts} onBrowse={(language = "") => turnTo({ ...ALL, language })} onSuspects={() => turnTo("suspects")} />
          <Made projects={count(facts.months.reduce((n, m) => n + m.how_many, 0))} />
        </>
      ) : (
        <p className="failed">Quiet, please…</p>
      )}
      <footer>
        <p>
          A mark is what an agent leaves on a commit: its own account, a line that names it, or a note in the message. We read the newest 100 commits of each project. A mark says an agent took part, not that no person did. Many agents never leave one, so no mark says nothing.
        </p>
        <p>The joke is on the word. Nobody’s project is scored here, and yours can be left out if you ask.</p>
        <p className="links">
          <a href="#suspects">Suspected malware</a>
          <a href={OPT_OUT}>Leave my project out</a>
          <a href={SOURCE}>Read the source</a>
          <a href="https://github.com/rlancer/exuvia/releases/tag/slopdex-data">Get the data</a>
          <a href="https://exuvia.run/">Made with exuvia</a>
        </p>
      </footer>
    </main>
  );
}
