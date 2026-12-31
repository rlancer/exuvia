import { useState } from "react";
import { MARK } from "./mark";

const SLUG = "privacy-laws";
const SOURCE = "https://github.com/rlancer/exuvia/tree/main/examples/privacy_laws";
/** A view inside a workbench has no address of its own. */
const IN_WORKBENCH = typeof location !== "undefined" && location.protocol === "about:";
const WORKBENCH =
  typeof location !== "undefined" && new RegExp(`^/demos/${SLUG}(/|$)`).test(location.pathname)
    ? "./workbench/"
    : `https://exuvia.run/demos/${SLUG}/workbench/`;

/** Whose page this is, and the way to what is behind it. Not in a workbench, which says both itself. */
export function Site() {
  if (IN_WORKBENCH) return null;
  return (
    <nav className="site" aria-label="exuvia">
      <a className="brand" href="https://exuvia.run/">
        <svg viewBox="0 0 32 32" width="24" height="24" strokeWidth="0.6" strokeLinejoin="round" aria-hidden="true">
          {MARK.map(([d, tone]) => <path key={d} d={d} fill={tone} stroke={tone} />)}
        </svg>
        <span>exuvia</span>
      </a>
      <a className="project" href={WORKBENCH} title="Inspect the Python, SQL and data behind this page">Workbench</a>
      <a href="#made">How it was made</a>
      <a href={`https://exuvia.run/examples/${SLUG}/`}>Build your own</a>
    </nav>
  );
}

const FILES: [string, string][] = [
  ["states.py", "the 50 states, so one that nobody found anything on shows as missing"],
  ["findings.py", "a small research agent for each state. Code looks for its quote on the page, and sends back one that isn’t there"],
  ["judged.py", "a second model tries to prove each answer wrong"],
  ["corrections.py", "what a person knows better. It stands in every later run"],
  ["matrix.sql", "every state and question, with how far to trust the answer"],
  ["changes.py", "what is no longer what it was"],
];

export function Made() {
  return (
    <section className="made" id="made">
      <h2>How it was made</h2>
      <Film id="FzWpgLVSAug" title="Watch: how to do deep research with exuvia" length="2:14" />
      <p>
        This is deep research in small steps: an exuvia project of six small files, each making a table for the next. To refresh it, run it again. A run that is stopped halfway keeps
        the states it has finished.
      </p>
      <ol>
        {FILES.map(([file, does]) => <li key={file}><b>{file}</b> {does}</li>)}
      </ol>
      <h3>Would one agent have done?</h3>
      <p>
        For the answers alone, yes. We put the same questions to a single agent, twice, and compared the dates and thresholds with three
        published trackers.
      </p>
      <table>
        <thead><tr><th /><th>One agent</th><th>This graph</th></tr></thead>
        <tbody>
          <tr><th scope="row">Right</th><td>98 and 97 of 98</td><td>98 of 98</td></tr>
          <tr><th scope="row">Cost</th><td>$0.29 and $0.39</td><td>about $5, over several runs</td></tr>
          <tr><th scope="row">Quotes checked by code</th><td>none</td><td>150 of 150</td></tr>
        </tbody>
      </table>
      <p>
        So for one quick answer, use one agent, which exuvia runs too. The graph is for answers you keep and have to defend: each can be checked
        and corrected, and the next run says what changed. A checked quote is not proof, though: the page itself can be out of date.
      </p>
      <p className="ways">
        {!IN_WORKBENCH && <a className="first" href={WORKBENCH}>Open the workbench</a>}
        <a href="https://exuvia.run/docs/deep-research/">Build research like this</a>
        <a href="https://exuvia.run/docs/editable-tables/">Let people correct a model</a>
        <a href="https://exuvia.run/docs/deploy-free/">Publish one like it</a>
        <a href={SOURCE}>Read the source</a>
      </p>
    </section>
  );
}

/** The film of the page. Nothing is asked of YouTube until it is played; a workbench has no room for a player, and there the link opens YouTube. */
function Film({ id, title, length }: { id: string; title: string; length: string }) {
  const [playing, setPlaying] = useState(false);
  if (playing)
    return (
      <iframe className="film" src={`https://www.youtube-nocookie.com/embed/${id}?autoplay=1&rel=0`} title={title} allowFullScreen
        allow="autoplay; encrypted-media; picture-in-picture; fullscreen" referrerPolicy="strict-origin-when-cross-origin" />
    );
  return (
    <a className={IN_WORKBENCH ? "film-link" : "film"} href={`https://youtu.be/${id}`} target="_blank" rel="noreferrer"
      onClick={(e) => {
        if (IN_WORKBENCH || e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        setPlaying(true);
      }}>
      {!IN_WORKBENCH && <img src={`https://i.ytimg.com/vi/${id}/maxresdefault.jpg`} alt="" loading="lazy" />}
      <span>▶ {title} <i>{length}</i></span>
    </a>
  );
}
