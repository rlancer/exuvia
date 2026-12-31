import { useState } from "react";
import { MARK } from "./mark";

const SLUG = "inflation-forecast";
export const SOURCE = "https://github.com/rlancer/exuvia/tree/main/examples/inflation_forecast";
/** A view inside a workbench has no address of its own. */
export const IN_WORKBENCH = typeof location !== "undefined" && location.protocol === "about:";
export const WORKBENCH =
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

/** The film of the page. Nothing is asked of YouTube until it is played; a workbench has no room for a player, and there the link opens YouTube. */
export function Film({ id, title, length }: { id: string; title: string; length: string }) {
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
