import { useEffect, useLayoutEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { rows, useQuery, useTable } from "exuvia";
import type { Platform, Ask, Curve, Fakes, FastStart, Month, Pace, Racer, Recompiled, Shift, Specimen, Suspect } from "./data";
import { ALL, count } from "./data";
import { Made, Site, SOURCE } from "./Exuvia";
import { ICON, Snout } from "./Pig";
import { How } from "./How";
import type { Page } from "./pages";
import { hashOf, pageOf, titleOf } from "./pages";
import { Project } from "./Project";
import type { Facts } from "./Report";
import { Report } from "./Report";
import { Slopdex } from "./Slopdex";
import { Suspects } from "./Suspects";
import { Year } from "./Year";
import "./styles.css";

const OPT_OUT = "https://github.com/rlancer/exuvia/issues/new?title=Slopdex%3A%20leave%20out%20owner%2Fname";

export default function App() {
  const coverageQ = useQuery(
    `select agent, repositories, pr_checked, pr_without_mark, branch_repos, config_repos from platform_coverage where repositories > 0 or coalesce(pr_without_mark, 0) > 0 or coalesce(branch_repos, 0) > 0 or coalesce(config_repos, 0) > 0 order by agent`,
  );
  const monthsQ = useQuery(`select month, ai_built, ai_heavy, how_many, read_on from arrivals order by month`);
  const paceQ = useQuery(`select year, through_month, how_many, over_100_commits_pct, released_pct, over_1000_commits from first_month order by year`);
  const racersQ = useQuery(`select repo, built, totals, first_day, last_day from star_race`);
  const startsQ = useQuery(`select year, reached_1000, within_a_week from fast_starts where year in (2025, 2026) order by year`);
  const gamesQ = useQuery(`select month, how_many, marked from recompiled order by month`);
  const shiftsQ = useQuery(`select language, pct_2025, pct_2026 from language_shift order by pct_2026 desc, language`);
  const fakesQ = useQuery(`select month, how_many, suspects, how_many_100, suspects_100, suspects_all, without_forks from fakes`);
  const specimensQ = useTable("specimens");
  const suspectsQ = useTable("suspect_list");
  const curvesQ = useTable("star_curves");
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
  const curves = useMemo(() => (curvesQ.data ? rows<Curve>(curvesQ.data) : null), [curvesQ.data]);
  const failed = [coverageQ, monthsQ, paceQ, racersQ, startsQ, gamesQ, shiftsQ, fakesQ, specimensQ, suspectsQ, curvesQ].some((q) => q.error);

  const [page, setPage] = useState<Page>(() => pageOf(typeof location === "undefined" ? "" : location.hash));
  // Where each page was left, to go back to.
  const places = useRef(new Map<string, number>());
  const back = useRef<number | null>(null);
  useEffect(() => {
    history.scrollRestoration = "manual";
    const moved = () => {
      back.current = places.current.get(location.hash) ?? 0;
      setPage(pageOf(location.hash));
    };
    addEventListener("popstate", moved);
    return () => removeEventListener("popstate", moved);
  }, []);
  useLayoutEffect(() => {
    if (back.current !== null) scrollTo({ top: back.current, behavior: "instant" });
    back.current = null;
  }, [page]);
  useEffect(() => {
    document.title = titleOf(page);
  }, [page]);
  useEffect(() => {
    document.querySelector('link[rel="icon"]')?.setAttribute("href", ICON);
  }, []);
  const go = (next: Page, step: "pushState" | "replaceState") => {
    setPage(next);
    try {
      history[step](null, "", hashOf(next) || location.pathname + location.search);
    } catch {
      /* no address in the workbench's sandbox */
    }
  };
  const turnTo = (next: Page) => {
    places.current.set(hashOf(page), scrollY);
    go(next, "pushState");
    scrollTo({ top: 0, behavior: "instant" });
  };
  const browse = (ask: Ask = ALL) => turnTo({ at: "slopdex", ask });
  // It is at the end of the report, which may have to be turned to first.
  const toMade = () => {
    if (page.at !== "report") turnTo({ at: "report" });
    requestAnimationFrame(() => requestAnimationFrame(() => document.getElementById("made")?.scrollIntoView()));
  };
  /** A link to another page of ours is turned to here: the workbench's sandbox has no addresses. */
  const onLink = (e: MouseEvent) => {
    const href = (e.target as Element).closest("a")?.getAttribute("href");
    if (!href?.startsWith("#") || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const next = pageOf(href);
    if (next.at === "report") return;
    e.preventDefault();
    turnTo(next);
  };
  const tab = (at: Page["at"], label: string, next: Page) => (
    <button aria-current={page.at === at ? "page" : undefined} onClick={() => turnTo(next)}>
      {label}
    </button>
  );
  const projects = facts?.months.reduce((n, m) => n + m.how_many, 0) ?? 0;

  return (
    <main className="slop" onClick={onLink}>
      <Site onMade={toMade} />
      <nav>
        <button className="name" onClick={() => turnTo({ at: "report" })} aria-label="The Sloppies">
          <Snout /> <span>The Sloppies</span>
        </button>
        <span>
          {tab("report", "Winners", { at: "report" })}
          {tab("slopdex", "The Slopdex", { at: "slopdex", ask: ALL })}
          {tab("year", "Your year", { at: "year", owner: "" })}
        </span>
      </nav>
      {failed ? (
        <p className="failed">The data did not load. Reload the page to try again.</p>
      ) : page.at === "slopdex" ? (
        <Slopdex all={all} ask={page.ask} onAsk={(ask) => go({ at: "slopdex", ask }, "replaceState")} />
      ) : page.at === "project" ? (
        <Project all={all} curves={curves} repo={page.repo} />
      ) : page.at === "year" ? (
        <Year all={all} owner={page.owner} onOwner={(owner) => turnTo({ at: "year", owner })} />
      ) : page.at === "suspects" ? (
        <Suspects all={suspects} />
      ) : facts && page.at === "how" ? (
        <How coverage={coverageQ.data ? rows<Platform>(coverageQ.data) : []} projects={projects} readOn={facts.months[0].read_on} />
      ) : facts ? (
        <>
          <Report facts={facts} all={all} onBrowse={(language = "") => browse({ ...ALL, language })} onSuspects={() => turnTo({ at: "suspects" })} />
          <Made projects={count(projects)} />
        </>
      ) : (
        <p className="failed">Quiet, please…</p>
      )}
      <footer>
        <p>
          We count agent credits in up to 100 recent default-branch commits. Signing varies by tool. A credit alone cannot tell us who wrote the code or how a project began.
        </p>
        <p>The joke is on the word. Nobody’s project is scored here, and yours can be left out if you ask.</p>
        <p className="links">
          <a href="#how">How we know</a>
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
