import { count, dateOf } from "./data";
import { SOURCE } from "./Exuvia";

const LABELS = [
  ["AI-built", "An agent’s mark on 80% or more of its recent commits"],
  ["AI-heavy", "On 50% to 79%"],
  ["Some AI", "On fewer"],
  ["No marks", "On none"],
  ["Too few commits", "Fewer than 10, too few to say"],
  ["Older project", "Has commits from before 2025, and moved to a new repository"],
  ["Suspected malware", "Goes by its install page, and not by its commits"],
];

/** What the numbers stand on, and what they can't say. */
export function How({ projects, readOn }: { projects: number; readOn: string }) {
  return (
    <section className="how">
      <h1>How we know</h1>
      <p className="lead">
        Agents leave tracks. We read {count(projects)} projects, looked for the tracks, and counted. Here is what that can tell you, and what it can’t.
      </p>

      <h2>What we read</h2>
      <p>
        Every public GitHub repository created since 1 January 2025 with 50 stars or more, on {dateOf(readOn)}. Of each we read its description, its releases and its newest 100 commits. Of the AI-built and AI-heavy ones with 1,000 stars we also read the day of every star.
      </p>

      <h2>What a mark is</h2>
      <ul>
        <li>The commit’s author is an agent’s own account.</li>
        <li>The message names an agent as co-author, or says it assisted.</li>
        <li>The message has a line that an agent adds, such as “Generated with Claude Code”.</li>
      </ul>
      <p>A person called Claude is not a mark. Merges, and routine bots such as Dependabot, are not counted at all.</p>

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

      <h2>What it can’t say</h2>
      <ul>
        <li>
          <b>That no person was there.</b> A mark says an agent took part. Somebody asked it to.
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
        A project is <a href="#suspects">on that list</a> when its install page hides an address that researchers reported for malware, or is scrambled and 20 or more accounts have a project with the same files. We ran none of it. It is a suspicion and not proof, and nothing there has an agent’s mark.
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
