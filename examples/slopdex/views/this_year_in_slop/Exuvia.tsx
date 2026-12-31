import { MARK } from "./mark";

export const SOURCE = "https://github.com/rlancer/exuvia/tree/main/examples/slopdex";
export const IN_WORKBENCH = typeof location !== "undefined" && location.protocol === "about:";
const WORKBENCH =
  typeof location !== "undefined" && (location.hostname === "slop.exuvia.run" || /^\/demos\/slopdex(\/|$)/.test(location.pathname))
    ? "./workbench/"
    : "https://slop.exuvia.run/workbench/";

/** The mark of exuvia. */
export function Mark() {
  return (
    <svg viewBox="0 0 32 32" width="26" height="26" strokeWidth="0.6" strokeLinejoin="round" aria-hidden="true">
      {MARK.map(([d, tone]) => (
        <path key={d} d={d} fill={tone} stroke={tone} />
      ))}
    </svg>
  );
}

function Graph() {
  return (
    <svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
      <circle cx="3.5" cy="4.5" r="2" />
      <circle cx="3.5" cy="11.5" r="2" />
      <circle cx="12.5" cy="8" r="2" />
      <path d="M5.4 5.2L10.6 7.3M5.4 10.8L10.6 8.7" />
    </svg>
  );
}

/** Whose page this is, and the way to what is behind it. Not in a workbench, which says both itself. */
export function Site({ onMade }: { onMade: () => void }) {
  if (IN_WORKBENCH) return null;
  return (
    <header className="site">
      <a className="brand" href="https://exuvia.run/">
        <Mark />
        <span>exuvia</span>
      </a>
      <a className="project" href={WORKBENCH} title="Inspect the Python, SQL and data behind this page">
        <Graph /> Workbench
      </a>
      <button onClick={onMade}>How it was made</button>
      <a className="own" href="https://exuvia.run/examples/slopdex/">
        Build your own
      </a>
    </header>
  );
}

export function Made({ projects }: { projects: string }) {
  return (
    <section className="made" id="made">
      <h2>This page has no server</h2>
      <p>
        It is an exuvia project: SQL and Python files that read what GitHub says about {projects} projects and work out every figure here, and a React view that draws them. Free GitHub Actions run the files and publish the result as static pages.
      </p>
      <ol>
        <li><b>catalogue.py, star_history.py</b> every project with its label, and its stars a day</li>
        <li><b>arrivals.sql</b> how many are AI-built, month by month</li>
        <li><b>first_month.sql</b> how fast new projects moved</li>
        <li><b>star_race.sql, fast_starts.sql</b> the stampede</li>
        <li><b>recompiled.sql</b> the games cupboard</li>
        <li><b>language_shift.sql</b> what it speaks</li>
        <li><b>fakes.sql, suspect_list.sql</b> the imitations</li>
        <li><b>specimens.sql, star_curves.sql</b> the cards of the Slopdex, and the stars on their pages</li>
      </ol>
      <p className="buttons">
        {!IN_WORKBENCH && (
          <a className="button dark open-project" href={WORKBENCH}>
            <Graph /> Open the workbench
          </a>
        )}
        <a className="button" href={SOURCE}>
          Read the source
        </a>
        <a className="button" href="https://exuvia.run/docs/nodes/">
          Write a step in Python or SQL
        </a>
        <a className="button" href="https://exuvia.run/docs/deploy-free/">
          Publish one like it
        </a>
      </p>
    </section>
  );
}
