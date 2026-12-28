import { useState, type ReactNode } from "react";
import { Awards } from "./Awards";
import { Ceremony } from "./Ceremony";
import type { Fakes, FastStart, Month, Pace, Racer, Recompiled, Shift, Specimen } from "./data";
import { count, dateOf, monthName, monthOf, siteUrl } from "./data";
import { Mark } from "./Exuvia";
import { Impostor, PigAtTerminal } from "./Pig";
import { picks } from "./picks";
import { Race } from "./Race";
import { Share } from "./Share";

export interface Facts {
  months: Month[];
  pace: Pace[];
  racers: Racer[];
  starts: FastStart[];
  games: Recompiled[];
  shifts: Shift[];
  fakes: Fakes;
}

const inYear = (months: Month[], year: string) => months.filter((m) => m.month.startsWith(year)).reduce((n, m) => n + m.ai_built + m.ai_heavy, 0);

export function Report({ facts, all, onBrowse, onSuspects }: { facts: Facts; all: Specimen[] | null; onBrowse: (language?: string) => void; onSuspects: () => void }) {
  const { months, pace, racers, starts } = facts;
  const [was, is] = pace;
  const cohort = (year: string) => {
    const total = months.filter((m) => m.month.startsWith(year)).reduce((n, m) => n + m.how_many, 0);
    const marked = inYear(months, year);
    return { marked: count(marked), total: count(total), pct: ((100 * marked) / total).toFixed(1) };
  };
  const c2026 = cohort("2026");
  const c2025 = cohort("2025");
  const span = `January to ${monthName(is.through_month)}`;
  return (
    <>
      <section className="hero">
        <div className="words">
          <h1>The Sloppies {picks.year}</h1>
          <p className="presented">
            Presented by{" "}
            <a href="https://exuvia.run/">
              <Mark />
              exuvia
            </a>
          </p>
          <p className="tagline">
            They called it slop. <span>It shipped.</span>
          </p>
          <p>
            The awards for the year’s most wonderful projects by independent makers and their AI agents. One Diamond and five winners, chosen from the <b>{c2026.marked}</b> of 2026 in the Slopdex.
          </p>
          <p className="note">
            Public non-fork repositories through {dateOf(months[0].read_on)}, judged by up to 100 recent commits (merges and routine bots excluded). Marks can change over time — <a href="#how">see how we know and where signing falls short</a>.
          </p>
          <p className="buttons">
            <a className="button dark" href="#awards">
              Meet the winners
            </a>
            <a className="button" href="#ceremony">
              Watch the ceremony
            </a>
            <a className="button" href="#arrivals">
              Read the report
            </a>
            <button className="button" onClick={() => onBrowse()}>
              Browse the Slopdex
            </button>
          </p>
        </div>
        <PigAtTerminal />
      </section>
      <Ceremony />
      <Awards all={all} />
      <Arrivals months={months} now={c2026} before={c2025} />
      <section className="pace">
        <div className="words">
          <h2>It does not appear to sleep</h2>
          <p>
            Every square is a new project that made 1,000 commits or more in its first month. That is over 30 a day. In 2025 there were {count(was.over_1000_commits)}. In 2026, over the same months, {count(is.over_1000_commits)}.
          </p>
        </div>
        <div className="herds">
          {[was, is].map((p) => (
            <figure key={p.year}>
              <figcaption>
                <b>{p.year}</b> {count(p.over_1000_commits)} projects
              </figcaption>
              <div className="herd" aria-hidden="true">
                {Array.from({ length: p.over_1000_commits }, (_, i) => (
                  <i key={i} />
                ))}
              </div>
            </figure>
          ))}
        </div>
        <div className="pairs">
          <Pair title="made 100 commits or more in their first month" was={was.over_100_commits_pct} is={is.over_100_commits_pct} />
          <Pair title="put out a release within 30 days" was={was.released_pct} is={is.released_pct} />
        </div>
        <p className="note">
          All {count(was.how_many + is.how_many)} projects created {span} in each year, excluding pre-2025 histories and suspected malware. First-month commits include merges and automation, and this comparison shows pace, not a proven effect of AI.
        </p>
      </section>
      <section className="running">
        <div className="words">
          <h2>Observe the stampede</h2>
          <p>
            Stars, week by week. Of the AI-built and AI-heavy projects created in 2025, {count(starts[0].within_a_week)} reached 1,000 stars by calendar day 7. Of those created in 2026, {count(starts[1].within_a_week)}.
          </p>
        </div>
        <Race racers={racers} />
        <p className="note">Stars each project still had at collection (creation is day 0; daily buckets aren’t an exact 168-hour window). Stars can be bought, and we can’t tell which were. Labels go by each project’s newest commits, so an early leader may have been written by hand at the time.</p>
      </section>
      <Games months={facts.games} />
      <Languages shifts={facts.shifts} onLanguage={onBrowse} />
      <Impostors fakes={facts.fakes} onSuspects={onSuspects} />
      <section className="onward">
        <PigAtTerminal asleep />
        <div className="words">
          <h2>At last, it sleeps</h2>
          <p>The terminal does not. By the time you have read this, something has shipped. The Slopdex has {count(months.reduce((n, m) => n + m.ai_built + m.ai_heavy, 0))} projects to go and meet. Approach slowly. Most are friendly and accept pull requests.</p>
          <p className="buttons">
            <button className="button dark" onClick={() => onBrowse()}>
              Browse the Slopdex
            </button>
            <a className="button" href="#year">
              See your own year
            </a>
            <Share label="Share the Sloppies" text={`The Sloppies ${picks.year}. They called it slop. It shipped.`} url={siteUrl()} />
          </p>
        </div>
      </section>
    </>
  );
}

function Pair({ title, was, is }: { title: string; was: number; is: number }) {
  return (
    <figure className="pair">
      <figcaption>New projects that {title}</figcaption>
      {[[2025, was] as const, [2026, is] as const].map(([year, pct]) => (
        <div key={year} className={`bar y${year}`}>
          <span>{year}</span>
          <span className="track">
            <i style={{ width: `${pct * 2}%` }} />
            <b>{Math.round(pct)}%</b>
          </span>
        </div>
      ))}
    </figure>
  );
}

interface Part {
  name: string;
  of: number;
}

/** A column a month. `parts` are from the bottom up. */
function Months<M extends { month: string }>({ months, parts, step, reading, children }: { months: M[]; parts: (m: M) => Part[]; step: number; reading: (m: M) => ReactNode; children?: ReactNode }) {
  const [on, setOn] = useState<number | null>(null);
  const total = (m: M) => parts(m).reduce((n, p) => n + p.of, 0);
  const most = Math.max(...months.map(total));
  const top = months.findIndex((m) => total(m) === most);
  const high = Math.ceil(most / step) * step;
  return (
    <figure className="chart">
      <figcaption>
        <span className="reading" aria-live="polite">
          <b>{monthOf(months[on ?? top].month)}</b> {reading(months[on ?? top])}
        </span>
        <span className="key">{children}</span>
      </figcaption>
      <div className="plot" onPointerLeave={() => setOn(null)}>
        {Array.from({ length: high / step + 1 }, (_, i) => (
          <span key={i} className="grid" style={{ bottom: `${((i * step) / high) * 100}%` }}>
            {i ? count(i * step) : ""}
          </span>
        ))}
        {months.map((m, i) => (
          <button
            key={m.month}
            className={i === (on ?? top) ? "column on" : "column"}
            aria-label={`${monthOf(m.month)}: ${parts(m).map((p) => `${p.of} ${p.name}`).join(", ")}`}
            onPointerEnter={() => setOn(i)}
            onFocus={() => setOn(i)}
            onBlur={() => setOn(null)}
          >
            {parts(m)
              .toReversed()
              .map((p) => (
                <i key={p.name} className={p.name} style={{ height: `${(p.of / high) * 100}%` }} />
              ))}
          </button>
        ))}
      </div>
      <div className="years" aria-hidden="true">
        {["2025", "2026"].map((y) => (
          <span key={y} style={{ flexGrow: months.filter((m) => m.month.startsWith(y)).length }}>
            {y}
          </span>
        ))}
      </div>
    </figure>
  );
}

interface Cohort {
  marked: string;
  total: string;
  pct: string;
}

function Arrivals({ months, now, before }: { months: Month[]; now: Cohort; before: Cohort }) {
  const total = (m: Month) => m.ai_built + m.ai_heavy;
  const top = months.reduce((a, b) => (total(b) > total(a) ? b : a));
  return (
    <section className="dark arrivals" id="arrivals">
      <div className="words">
        <h2>The population is growing</h2>
        <p>
          In {monthOf(months[0].month)}, {count(total(months[0]))} of them were born. In {monthOf(top.month)}, {count(total(top))}. Nobody is quite sure what they eat.
        </p>
        <p>
          In all, GitHub gained <b>{now.marked}</b> projects in 2026 (of {now.total} with 50 stars or more, {now.pct}%) with an agent’s mark on at least half their recent commits. In 2025 it was {before.marked} of {before.total} ({before.pct}%). We went to observe them where they live.
        </p>
      </div>
      <Months
        months={months}
        step={500}
        parts={(m) => [
          { name: "built", of: m.ai_built },
          { name: "heavy", of: m.ai_heavy },
        ]}
        reading={(m) => `${count(m.ai_built)} AI-built, ${count(m.ai_heavy)} AI-heavy, of ${count(m.how_many)} new projects`}
      >
        <span className="built">AI-built: 80% or more of recent eligible commits marked</span>
        <span className="heavy">AI-heavy: 50% to under 80%</span>
      </Months>
      <p className="note">
        By the month each project was created, counted on {dateOf(months[0].read_on)}. Newer projects have had less time to reach 50 stars. Older projects may have adopted agents later.
      </p>
    </section>
  );
}

function Games({ months }: { months: Recompiled[] }) {
  const inYear = (y: string) => months.filter((m) => m.month.startsWith(y));
  const sum = (list: Recompiled[], of: "how_many" | "marked") => list.reduce((n, m) => n + m[of], 0);
  const top = months.reduce((a, b) => (b.how_many > a.how_many ? b : a));
  const all = sum(inYear("2026"), "how_many");
  return (
    <section className="dark games">
      <div className="words">
        <h2>It has found the games cupboard</h2>
        <p>
          Taking a finished program apart, so that it runs on a machine it was never made for, used to be a hobby for the very patient. In 2025, {count(sum(inYear("2025"), "how_many"))} new projects said they were doing it. In 2026, {count(all)}, and {count(top.how_many)} of those in {monthOf(top.month).split(" ")[0]} alone. The search includes games and other software.
        </p>
        <p>{Math.round((100 * sum(inYear("2026"), "marked")) / all)}% of this year’s have a mark in the recent commits we read.</p>
      </div>
      <Months
        months={months}
        step={100}
        parts={(m) => [
          { name: "marked", of: m.marked },
          { name: "unmarked", of: m.how_many - m.marked },
        ]}
        reading={(m) => `${count(m.how_many)} new, ${count(m.marked)} with an agent’s mark`}
      >
        <span className="marked">With an agent’s mark</span>
        <span className="unmarked">No marks seen</span>
      </Months>
      <p className="note">Projects whose description says they recompile or decompile something, so this is approximate. The newest months will still grow.</p>
    </section>
  );
}

function Languages({ shifts, onLanguage }: { shifts: Shift[]; onLanguage: (language: string) => void }) {
  const high = Math.ceil(Math.max(...shifts.flatMap((l) => [l.pct_2025, l.pct_2026])) / 10) * 10;
  const at = (pct: number) => `${(pct / high) * 100}%`;
  const of = (name: string) => shifts.find((l) => l.language === name);
  const [cpp, c] = [of("C++"), of("C")];
  return (
    <section className="languages">
      <div className="words">
        <h2>It is learning the difficult ones</h2>
        <p>
          Python and TypeScript still lead the marked projects.{" "}
          {cpp && c && `But C++ went from ${Math.round(cpp.pct_2025)}% of its projects to ${Math.round(cpp.pct_2026)}%, and C from ${Math.round(c.pct_2025)}% to ${Math.round(c.pct_2026)}%.`} Pick a language to meet its speakers.
        </p>
      </div>
      <p className="key">
        <span className="was">2025</span>
        <span className="is">2026</span>
      </p>
      <ul className="shifts">
        {shifts.map((l) => (
          <li key={l.language}>
            <button onClick={() => onLanguage(l.language)}>
              <span className="tongue">{l.language}</span>
              <span className="rail" aria-hidden="true">
                <i className="way" style={{ left: at(Math.min(l.pct_2025, l.pct_2026)), width: at(Math.abs(l.pct_2025 - l.pct_2026)) }} />
                <i className="was" style={{ left: at(l.pct_2025) }} />
                <i className="is" style={{ left: at(l.pct_2026) }} />
              </span>
              <span className="change">
                {Math.round(l.pct_2025)}% to <b>{Math.round(l.pct_2026)}%</b>
              </span>
            </button>
          </li>
        ))}
      </ul>
      <p className="note">The main language of AI-built and AI-heavy projects, by the year they were created, as a share of those that have one.</p>
    </section>
  );
}

function Hundred({ of, out, title }: { of: number; out: number; title: string }) {
  const pct = Math.round((100 * of) / out);
  return (
    <figure className="hundred">
      <div role="img" aria-label={`${pct} of 100 squares are filled`}>
        {Array.from({ length: 100 }, (_, i) => (
          <i key={i} className={i < pct ? "bad" : ""} />
        ))}
      </div>
      <figcaption>
        <b>{pct}%</b> {title}
      </figcaption>
    </figure>
  );
}

function Impostors({ fakes, onSuspects }: { fakes: Fakes; onSuspects: () => void }) {
  const month = monthOf(fakes.month).split(" ")[0];
  return (
    <section className="impostors">
      <div className="words">
        <Impostor />
        <h2>Beware of imitations</h2>
        <p>
          Not everything with a snout is a pig. Of the projects created in {month} with 50 stars or more, {count(fakes.suspects)} triggered our malware-page screen: bait that poses as a popular app, with stars to match. {count(fakes.without_forks)} of the {count(fakes.suspects_all)} flagged in all have no forks.
        </p>
        <p>Only projects with at most two forks were screened. The percentages show flags among all collected repositories in each group; flags are a suspicion, not proof, and the true malware rate is unknown.</p>
        <button className="button" onClick={onSuspects}>
          See the suspects
        </button>
      </div>
      <div className="hundreds">
        <Hundred of={fakes.suspects} out={fakes.how_many} title={`of ${month}’s new projects with 50 stars or more`} />
        <Hundred of={fakes.suspects_100} out={fakes.how_many_100} title="of those with 100 or more" />
      </div>
      <p className="note">Filled squares are suspected malware. Earlier bait may be gone from GitHub already, so other months can’t be compared with this one.</p>
    </section>
  );
}
