import { count, dateOf, type Platform } from "./data";
import { SOURCE } from "./Exuvia";

const LABELS = [
  ["AI-built", "Marks on 80% or more of recent eligible commits"],
  ["AI-heavy", "On at least 50% and under 80%"],
  ["Some AI", "On fewer"],
  ["No marks", "On none"],
  ["Too few commits", "Fewer than 10, too few to say"],
  ["Older project", "Has history from before 2025"],
  ["Suspected malware", "Goes by its install page, and not by its commits"],
];

/** What the numbers stand on, and what they can't say. */
export function How({ projects, readOn, coverage }: { projects: number; readOn: string; coverage: Platform[] }) {
  return (
    <section className="how">
      <h1>How we know</h1>
      <p className="lead">
        Agents leave tracks. We read {count(projects)} projects, looked for the tracks, and counted. Here is what that can tell you, and what it can’t.
      </p>

      <h2>What we read</h2>
      <p>
        We searched public non-fork GitHub repositories created since January 2025 with at least 50 stars. The latest observations are from {dateOf(readOn)}. Deleted, private, opted-out or unavailable projects can be missing. Newer projects have had less time to earn stars.
      </p>

      <h2>What a mark is</h2>
      <ul>
        <li>The commit’s author is an agent’s own account.</li>
        <li>The message names an agent as co-author, or says it assisted.</li>
        <li>The message has a line that an agent adds, such as “Generated with Claude Code”.</li>
      </ul>
      <p>We start with up to 100 recent default-branch commits, then remove likely merges and recognized routine bots. At least ten remaining commits are needed for a mark label. We count each commit once even when it credits several agents.</p>

      <h2>What the labels mean</h2>
      <table>
        <tbody>
          {LABELS.map(([label, means]) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              <td>{means}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <h2>Where we saw each signal</h2>
      <p>
        Each row counts repositories across the full catalogue, including short and older histories, and a project can appear in several rows. Some tools sign almost every commit and others almost never do, so this table is not a usage ranking.
      </p>
      {coverage.length > 0 && (
        <>
          <p>
            {coverage[0].pr_checked
              ? `Alongside commit credits, we checked up to 20 recently updated merged pull requests and setup files across ${count(coverage[0].pr_checked)} repositories. “PR only” counts bot authors or task links without a recent commit credit for that tool (which can include automated reviews); “Branch” counts merged branch prefixes; “Config” counts tool-specific setup files (shared AGENTS.md is excluded). None of those changes a project’s label. A dash means not tracked for that tool; tools with zero sightings across all columns are omitted.`
              : "This snapshot predates pull request checks. Dashes mean unavailable data."}
          </p>
          <div className="table-wrap">
            <table className="coverage">
              <thead>
                <tr>
                  <th>Agent</th>
                  <th>Commit mark</th>
                  <th>PR only</th>
                  <th>Branch</th>
                  <th>Config</th>
                </tr>
              </thead>
              <tbody>
                {coverage.map((p) => (
                  <tr key={p.agent}>
                    <th scope="row">{p.agent}</th>
                    <td>{count(p.repositories)}</td>
                    <td>{p.pr_without_mark == null ? "—" : count(p.pr_without_mark)}</td>
                    <td>{p.branch_repos == null ? "—" : count(p.branch_repos)}</td>
                    <td>{p.config_repos == null ? "—" : count(p.config_repos)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      <h2>What it can’t say</h2>
      <ul>
        <li>
          <b>That no person was there.</b> A credit can be added manually. It cannot measure how much code an agent wrote.
        </li>
        <li>
          <b>That a project without marks was written by hand.</b> Many agents never sign, and signing can be turned off.
        </li>
        <li>
          <b>Which agent is used the most.</b> One that signs every commit shows up far more than one that doesn’t.
        </li>
        <li>
          <b>What most of GitHub is like.</b> Most projects never get 50 stars, and stars can be bought.
        </li>
        <li>
          <b>How a project began.</b> The newest 100 commits decide its label, so a long one is judged by its recent work.
        </li>
        <li>
          <b>Whether any of it is good.</b> The name is a joke about the word. Nobody’s project is scored.
        </li>
      </ul>

      <h2>Suspected malware</h2>
      <p>
        We screen projects with at most two forks. The <a href="#suspects">public list</a> only names pages referencing a domain reported for malware. Counts also include related-domain references and a script pattern combined with matching top-level filenames across at least 20 owners. Those checks can make mistakes. We ran no project code.
      </p>

      <h2>Leave me out</h2>
      <p>
        <a href="https://github.com/rlancer/exuvia/issues/new?title=Slopdex%3A%20leave%20out%20owner%2Fname">Open an issue</a> that names a project, or an owner for all of theirs, and it goes with the next update of this page. We keep no name or email address of a person, apart from what is in a project’s own name and description.
      </p>

      <h2>Check it</h2>
      <p>
        The <a href={SOURCE}>code</a> that decides all this is public, and so is <a href="https://github.com/rlancer/exuvia/releases/tag/slopdex-data">the data</a>, with a row for every project.
      </p>
    </section>
  );
}
