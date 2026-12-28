import { useMemo, useState } from "react";
import type { Curve, Specimen } from "./data";
import { agentsOf, count, dateOf, firstRelease, labelOf, monthOf, ownerOf, projectUrl, siteUrl, some } from "./data";
import { hashOf } from "./pages";
import { awardOf, picks } from "./picks";
import { Share } from "./Share";
import built from "./ai-built.svg";
import heavy from "./ai-heavy.svg";
import diamond from "./sloppy-diamond.svg";
import runnerUp from "./sloppy-runner-up.svg";
import winner from "./sloppy-winner.svg";

const DAY = 86_400_000;
const WON = { diamond, winner, "runner-up": runnerUp };
const pageHref = (repo: string) => hashOf({ at: "project", repo });

function GitHub({ repo, children }: { repo: string; children: string }) {
  return (
    <a href={`https://github.com/${repo}`} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

function Tracks({ p }: { p: Specimen }) {
  return (
    <div className="tracks">
      <p>
        <b>{labelOf(p)}</b> {p.commits_marked} of {p.commits_read} recent commits marked ({p.marked_pct}%).{p.agents ? ` Credits include ${agentsOf(p)}.` : " Credits name models only."}
      </p>
      <span className="meter" aria-hidden="true">
        <i className={p.built ? "built" : "heavy"} style={{ width: `${p.marked_pct}%` }} />
      </span>
    </div>
  );
}

/** One project. Its name and description are a stranger's words, and only ever text. */
export function Card({ p }: { p: Specimen }) {
  const [owner, name] = p.repo.split("/");
  const award = awardOf(p.repo);
  return (
    <article className="card">
      {award && <p className="won">{award.title}</p>}
      <header>
        <h3>
          <a href={pageHref(p.repo)}>
            <small>{owner}/</small>
            {name}
          </a>
        </h3>
        <p className="stars">
          <b>{count(p.stars)}</b> {p.stars === 1 ? "star" : "stars"}
        </p>
      </header>
      <p className="about" dir="auto">
        {p.about || <em>No description. It keeps to itself.</em>}
      </p>
      <Tracks p={p} />
      <dl>
        <Fact name="Born">{dateOf(p.created)}</Fact>
        <Fact name="First month">{some(p.first_month, "commit")}</Fact>
        <Fact name="First release">{p.days_to_release === null ? "None seen" : firstRelease(p.days_to_release)}</Fact>
        <Fact name="Written in">{p.language || "No code language"}</Fact>
      </dl>
      <p className="out">
        <GitHub repo={p.repo}>Open on GitHub</GitHub>
      </p>
    </article>
  );
}

function Fact({ name, children }: { name: string; children: string }) {
  return (
    <div>
      <dt>{name}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/** The page of one project. */
export function Project({ all, curves, repo }: { all: Specimen[] | null; curves: Curve[] | null; repo: string }) {
  const p = useMemo(() => all?.find((s) => s.repo.toLowerCase() === repo.toLowerCase()), [all, repo]);
  const near = useMemo(() => {
    if (!all || !p) return [];
    const at = all.indexOf(p);
    // They come with the most stars first, so its neighbours in the list are its size.
    return all
      .map((s, i) => ({ s, off: Math.abs(i - at) }))
      .filter(({ s }) => s !== p && s.language === p.language)
      .sort((a, b) => a.off - b.off)
      .slice(0, 3)
      .map(({ s }) => s);
  }, [all, p]);
  if (!all) return <p className="failed">Quiet, please…</p>;
  if (!p)
    return (
      <section className="sheet">
        <h1>No sightings</h1>
        <p className="lead">
          {repo || "That project"} is not in the Slopdex. It holds projects created since 2025 with 50 stars or more, and an agent’s mark on at least half their recent commits. Not being here says nothing about a project.
        </p>
        <p className="buttons">
          <a className="button dark" href="#slopdex">
            Browse the Slopdex
          </a>
          <a className="button" href="#how">
            How we know
          </a>
        </p>
      </section>
    );
  const [owner, name] = p.repo.split("/");
  const award = awardOf(p.repo);
  const curve = curves?.find((c) => c.repo === p.repo);
  return (
    <section className="sheet">
      <div className="specimen">
        {award && (
          <p className="award">
            {award.title}, The Sloppies {picks.year}
          </p>
        )}
        <h1>
          <a href={hashOf({ at: "year", owner })}>{owner}/</a>
          {name}
        </h1>
        <p className="lead" dir="auto">
          {p.about || <em>No description. It keeps to itself.</em>}
        </p>
        <Tracks p={p} />
        <dl>
          <Fact name="Stars">{count(p.stars)}</Fact>
          <Fact name="Forks">{count(p.forks)}</Fact>
          <Fact name="Born">{dateOf(p.created)}</Fact>
          <Fact name="Written in">{p.language || "No code language"}</Fact>
          <Fact name="First month">{some(p.first_month, "commit")}</Fact>
          <Fact name="Commits in all">{count(p.commits)}</Fact>
          <Fact name="First release">{p.days_to_release === null ? "None seen" : firstRelease(p.days_to_release)}</Fact>
          <Fact name="Releases">{count(p.releases)}</Fact>
          <Fact name="Recent authors">{count(p.people)}</Fact>
          <Fact name="Mark changes">{some(p.handoffs, "time")}</Fact>
        </dl>
        {p.early_read != null && <p>First 30 days, up to 100 commits sampled. {p.early_marked} of {p.early_read} eligible commits carried a mark.</p>}
        {p.pr_agents && <p>Task links or bot authors in {p.prs_read} sampled merged pull requests include {p.pr_agents}.</p>}
        {p.branch_agents && <p>Branch prefixes matched {p.branch_agents}.</p>}
        {p.setup_files && <p>Configuration files or folders include {p.setup_files}.</p>}
        {(p.pr_agents || p.branch_agents || p.setup_files) && <p className="note">These additional clues do not affect the commit label.</p>}
        {p.archived && <p>Its owner has archived it.</p>}
        <p className="buttons">
          <a className="button dark" href={`https://github.com/${p.repo}`} target="_blank" rel="noopener noreferrer">
            Open on GitHub
          </a>
          <Share label="Share this specimen" text={award ? `${p.repo}: ${award.title}, The Sloppies ${picks.year}` : `${p.repo} is in the Slopdex`} url={projectUrl(p)} />
        </p>
        <p className="note">Authors are distinct recent identities after agent accounts are excluded. “Mark changes” counts how often a commit with an agent’s mark followed one without, or the other way round, in the newest 100.</p>
      </div>
      {curve && <Stars curve={curve} />}
      <Badge p={p} />
      {near.length > 0 && (
        <div className="near">
          <h2>Seen nearby</h2>
          <ul className="cards">
            {near.map((s) => (
              <li key={s.repo}>
                <Card p={s} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function Stars({ curve }: { curve: Curve }) {
  const at = useMemo(() => curve.totals.split(" ").map(Number), [curve]);
  const [on, setOn] = useState<number | null>(null);
  const last = at.length - 1;
  const most = at[last];
  const day = (i: number) => new Date(Date.parse(curve.last_day) - (last - i) * 7 * DAY).toISOString().slice(0, 10);
  const x = (i: number) => (last ? (i / last) * 100 : 100);
  const y = (n: number) => 100 - (n / most) * 100;
  const line = at.map((n, i) => `${i ? "L" : "M"}${x(i)} ${y(n)}`).join("");
  const shown = on ?? last;
  return (
    <figure className="curve">
      <figcaption>
        <h2>Its stars</h2>
        <span aria-live="polite">
          <b>{count(at[shown])}</b> by {dateOf(day(shown))}
        </span>
      </figcaption>
      <div
        className="field"
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          setOn(Math.max(0, Math.min(last, Math.round(((e.clientX - box.left) / box.width) * last))));
        }}
        onPointerLeave={() => setOn(null)}
      >
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" role="img" aria-label={`From ${count(at[0])} stars by ${dateOf(day(0))} to ${count(most)} by ${dateOf(day(last))}`}>
          <path className="under" d={`${line}L100 100L0 100z`} />
          <path className="line" d={line} vectorEffect="non-scaling-stroke" />
        </svg>
        <i style={{ left: `${x(shown)}%`, top: `${y(at[shown])}%` }} />
      </div>
      <p className="ends">
        <span>{monthOf(day(0))}</span>
        <span>{monthOf(day(last))}</span>
      </p>
      <p className="note">Of the stars it still has, week by week.</p>
    </figure>
  );
}

function Badge({ p }: { p: Specimen }) {
  const [said, setSaid] = useState("");
  const award = awardOf(p.repo);
  const name = award ? `The Sloppies ${picks.year}: ${award.title}` : `Slopdex: ${labelOf(p)}`;
  const file = award ? `sloppy-${award.badge}` : labelOf(p).toLowerCase();
  const code = `[![${name}](${siteUrl()}badge/${file}.svg)](${projectUrl(p)})`;
  return (
    <div className="badge">
      <h2>Is it yours?</h2>
      <p>{award ? "It won a badge. This goes in the README:" : "Wear it with pride. This goes in the README:"}</p>
      <img src={award ? WON[award.badge] : p.built ? built : heavy} alt={name} height="20" />
      <code>{code}</code>
      <p className="buttons">
        <button
          className="button"
          aria-live="polite"
          onClick={() =>
            navigator.clipboard.writeText(code).then(
              () => setSaid("Copied"),
              () => setSaid("Select the text above"),
            )
          }
        >
          {said || "Copy the badge"}
        </button>
        <a className="button" href={hashOf({ at: "year", owner: ownerOf(p.repo) })}>
          {ownerOf(p.repo)}’s Year in Slop
        </a>
      </p>
      <p className="note">
        Would you rather not be here? <a href={`https://github.com/rlancer/exuvia/issues/new?title=${encodeURIComponent(`Slopdex: leave out ${p.repo}`)}`}>Ask, and it goes</a>.
      </p>
    </div>
  );
}
