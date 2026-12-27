import { useState } from "react";
import type { Month, Pace } from "./data";
import { count, dateOf, monthName, monthOf } from "./data";
import { PigAtTerminal } from "./Pig";

const inYear = (months: Month[], year: string) => months.filter((m) => m.month.startsWith(year)).reduce((n, m) => n + m.ai_built + m.ai_heavy, 0);

export function Report({ months, pace, onBrowse }: { months: Month[]; pace: Pace[]; onBrowse: () => void }) {
  const [was, is] = pace;
  const span = `January to ${monthName(is.through_month)}`;
  return (
    <>
      <section className="hero">
        <div className="words">
          <h1>
            They called it slop. <span>It shipped.</span>
          </h1>
          <p>
            GitHub gained <b>{count(inYear(months, "2026"))}</b> projects in 2026 with 50 stars or more and an AI agent’s mark on at least half their commits. In 2025 it was {count(inYear(months, "2025"))}. We went to observe them where they live.
          </p>
          <p className="buttons">
            <a className="button dark" href="#arrivals">
              Read the report
            </a>
            <button className="button" onClick={onBrowse}>
              Browse the Slopdex
            </button>
          </p>
        </div>
        <PigAtTerminal />
      </section>
      <Arrivals months={months} />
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
          All {count(was.how_many + is.how_many)} projects with 50 stars or more created {span} of each year, whoever or whatever wrote them. Not counted are older projects that moved to a new repository.
        </p>
      </section>
      <section className="onward">
        <h2>See them for yourself</h2>
        <p>The Slopdex has every one of them we could find. Approach slowly. Most are friendly and accept pull requests.</p>
        <button className="button dark" onClick={onBrowse}>
          Browse the Slopdex
        </button>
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

function Arrivals({ months }: { months: Month[] }) {
  const [on, setOn] = useState<number | null>(null);
  const total = (m: Month) => m.ai_built + m.ai_heavy;
  const most = Math.max(...months.map(total));
  const top = months.findIndex((m) => total(m) === most);
  const at = months[on ?? top];
  const step = 500;
  const high = Math.ceil(most / step) * step;
  return (
    <section className="arrivals" id="arrivals">
      <div className="words">
        <h2>The population is growing</h2>
        <p>
          In {monthOf(months[0].month)}, {count(total(months[0]))} of them were born. In {monthOf(months[top].month)}, {count(most)}. Nobody is quite sure what they eat.
        </p>
      </div>
      <figure className="chart">
        <figcaption>
          <span className="reading" aria-live="polite">
            <b>{monthOf(at.month)}</b> {count(at.ai_built)} AI-built, {count(at.ai_heavy)} AI-heavy, of {count(at.how_many)} new projects
          </span>
          <span className="key">
            <span className="built">AI-built: 80% or more of commits marked</span>
            <span className="heavy">AI-heavy: 50% to 79%</span>
          </span>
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
              aria-label={`${monthOf(m.month)}: ${m.ai_built} AI-built, ${m.ai_heavy} AI-heavy`}
              onPointerEnter={() => setOn(i)}
              onFocus={() => setOn(i)}
              onBlur={() => setOn(null)}
            >
              <i className="heavy" style={{ height: `${(m.ai_heavy / high) * 100}%` }} />
              <i className="built" style={{ height: `${(m.ai_built / high) * 100}%` }} />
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
      <p className="note">
        By the month each project was created, counted on {dateOf(months[0].read_on)}. A project is counted once it has 50 stars, so the newest months will still grow.
      </p>
    </section>
  );
}
