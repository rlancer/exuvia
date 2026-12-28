import { useEffect, useMemo, useRef, useState } from "react";
import type { Specimen } from "./data";
import { count, ownerOf, siteUrl, some, tally } from "./data";
import { hashOf } from "./pages";
import { PigAtTerminal } from "./Pig";
import { picks } from "./picks";
import { Card } from "./Project";
import { Share } from "./Share";

const YEAR = "2026";

interface Summary {
  owner: string;
  projects: Specimen[];
  stars: number;
  commits: number;
  agents: string[];
  kind: { name: string; why: string };
}

/** What sort of animal it is, from what its projects did. All of them are compliments. */
function kindOf(list: Specimen[], stars: number): Summary["kind"] {
  const busiest = list.reduce((a, b) => (b.first_month > a.first_month ? b : a));
  const turns = Math.max(...list.map((p) => p.handoffs));
  const quickest = Math.min(...list.map((p) => p.days_to_release ?? Infinity));
  if (stars >= 10_000) return { name: "The Crowd Pleaser", why: `Watched by ${count(stars)} stars, and typing anyway.` };
  if (list.length >= 5) return { name: "The Whole Herd", why: `${count(list.length)} projects, all of them out at once.` };
  if (busiest.first_month >= 1000) return { name: "The Night Shift", why: `${count(busiest.first_month)} commits in one project’s first month.` };
  if (quickest < 1) return { name: "The Early Bird", why: "A first release within a day." };
  if (turns >= 30) return { name: "The Good Listener", why: `Took turns with an agent ${count(turns)} times across recent commits.` };
  return { name: "The Steady Grazer", why: "Unhurried, content, and still shipping." };
}

export function Year({ all, owner, onOwner }: { all: Specimen[] | null; owner: string; onOwner: (owner: string) => void }) {
  const [typed, setTyped] = useState(owner);
  useEffect(() => setTyped(owner), [owner]);
  const theirs = useMemo(() => (all && owner ? all.filter((p) => ownerOf(p.repo).toLowerCase() === owner.toLowerCase()) : []), [all, owner]);
  const year = useMemo<Summary | null>(() => {
    const projects = theirs.filter((p) => p.created.startsWith(YEAR));
    if (!projects.length) return null;
    const stars = projects.reduce((n, p) => n + p.stars, 0);
    return {
      owner: ownerOf(projects[0].repo),
      projects,
      stars,
      commits: projects.reduce((n, p) => n + p.commits, 0),
      agents: tally(projects, (p) => p.agents.split(", ")).map(([a]) => a),
      kind: kindOf(projects, stars),
    };
  }, [theirs]);
  const winners = [picks.top, ...picks.categories.map((c) => c.winner)].filter((w) => all?.some((p) => p.repo === w.repo)).map((w) => ownerOf(w.repo));

  return (
    <section className="year">
      <h1>{year ? `${year.owner}’s Year in Slop` : "Your Year in Slop"}</h1>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          // A name, however it was pasted: @name, name/project or the address of either.
          onOwner(typed.trim().replace(/^(https?:\/\/)?(www\.)?github\.com\//i, "").replace(/^@/, "").split("/")[0]);
        }}
      >
        <label>
          <span>A GitHub name, of a person or an organization</span>
          <input value={typed} placeholder="octocat" autoCapitalize="none" autoCorrect="off" spellCheck={false} onChange={(e) => setTyped(e.target.value)} />
        </label>
        <button className="button dark">Look</button>
      </form>
      {!owner && (
        <div className="invite">
          <div>
            <p>Give us a GitHub name, and we look up what it shipped in {YEAR}: the projects, the stars, and what sort of animal it is. There is a picture to keep.</p>
            {winners.length > 0 && (
              <p>
                Or look in on a winner:{" "}
                {winners.map((name, i) => (
                  <span key={name}>
                    {i > 0 && ", "}
                    <a href={hashOf({ at: "year", owner: name })}>{name}</a>
                  </span>
                ))}
              </p>
            )}
          </div>
          <PigAtTerminal />
        </div>
      )}
      {owner && !all && <p>Quiet, please…</p>}
      {owner && all && !year && (
        <div className="missing">
          <h2>No sightings of {owner} in {YEAR}</h2>
          <p>
            {theirs.length
              ? `${some(theirs.length, "project")} from 2025 ${theirs.length === 1 ? "is" : "are"} in the Slopdex, though.`
              : "We only know projects with 50 stars or more, whose recent commits mostly carry an agent’s mark. A quiet year here can have been a loud one everywhere else."}
          </p>
        </div>
      )}
      {year && <Result year={year} />}
      {!year && theirs.length > 0 && <Cards list={theirs} />}
    </section>
  );
}

function Cards({ list }: { list: Specimen[] }) {
  return (
    <ul className="cards">
      {list.map((p) => (
        <li key={p.repo}>
          <Card p={p} />
        </li>
      ))}
    </ul>
  );
}

function Result({ year }: { year: Summary }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const pig = useRef<HTMLDivElement>(null);
  const [said, setSaid] = useState("");
  useEffect(() => {
    let gone = false;
    const svg = pig.current?.querySelector("svg");
    if (!svg) return;
    const copy = svg.cloneNode(true) as SVGElement;
    copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    copy.setAttribute("width", "720");
    copy.setAttribute("height", "520");
    const image = new Image();
    image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(copy))}`;
    void Promise.allSettled([image.decode(), document.fonts.load("400 80px Bowlby"), document.fonts.load("600 36px Hanken")]).then(() => {
      if (!gone && canvas.current) draw(canvas.current, year, image);
    });
    return () => {
      gone = true;
    };
  }, [year]);

  const save = () =>
    canvas.current?.toBlob((blob) => {
      if (!blob) return setSaid("Your browser would not make it");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `year-in-slop-${year.owner}.png`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 10_000);
      setSaid("Saved");
    }, "image/png");
  const { kind } = year;
  return (
    <>
      <div className="result">
        <canvas ref={canvas} width={1080} height={1350} role="img" aria-label={`${year.owner}’s Year in Slop: ${kind.name}. ${some(year.projects.length, "project")}, ${some(year.stars, "star")}, ${some(year.commits, "commit")}.`} />
        <div className="hidden" ref={pig} aria-hidden="true">
          <PigAtTerminal />
        </div>
        <div>
          <h2>{kind.name}</h2>
          <p>{kind.why}</p>
          {year.agents.length > 0 && <p>Seen in the company of {year.agents.join(", ").replace(/, ([^,]*)$/, " and $1")}.</p>}
          <p className="buttons">
            <button className="button dark" onClick={save} aria-live="polite">
              {said || "Save the picture"}
            </button>
            <Share label="Share the link" text={`${year.owner}’s Year in Slop: ${kind.name}`} url={`${siteUrl()}${hashOf({ at: "year", owner: year.owner })}`} />
          </p>
          <p className="note">Projects created in {YEAR} with 50 stars or more and an agent’s mark on at least half their recent eligible commits. The commits are everybody’s who worked on them.</p>
        </div>
      </div>
      <Cards list={year.projects} />
    </>
  );
}

/** The picture to share, 1080 x 1350. */
function draw(canvas: HTMLCanvasElement, year: Summary, pig: HTMLImageElement) {
  const c = canvas.getContext("2d");
  if (!c) return;
  const [INK, PIG, SCREEN] = ["#2b0b22", "#ffaccd", "#c6ff4a"];
  const fit = (text: string, size: number, width: number) => {
    do c.font = `400 ${size}px Bowlby, "Arial Black", sans-serif`;
    while (c.measureText(text).width > width && (size -= 2) > 20);
  };
  c.fillStyle = PIG;
  c.fillRect(0, 0, 1080, 1350);
  c.fillStyle = INK;
  c.textBaseline = "alphabetic";
  fit(`${year.owner}’s`, 92, 930);
  c.fillText(`${year.owner}’s`, 75, 150);
  fit("Year in Slop", 92, 930);
  c.fillText("Year in Slop", 75, 252);
  c.beginPath();
  c.roundRect(75, 296, 930, 210, 26);
  c.fill();
  c.fillStyle = SCREEN;
  fit(year.kind.name, 74, 850);
  c.fillText(year.kind.name, 113, 398);
  c.fillStyle = "#fff";
  let size = 36;
  do c.font = `600 ${size}px Hanken, system-ui, sans-serif`;
  while (c.measureText(year.kind.why).width > 850 && --size > 18);
  c.fillText(year.kind.why, 113, 462);
  c.fillStyle = INK;
  const facts: [string, string][] = [
    [count(year.projects.length), year.projects.length === 1 ? "project" : "projects"],
    [count(year.stars), year.stars === 1 ? "star" : "stars"],
    [count(year.commits), year.commits === 1 ? "commit" : "commits"],
  ];
  facts.forEach(([n, what], i) => {
    const x = 75 + i * 318;
    fit(n, 70, 262);
    c.fillText(n, x, 618);
    c.font = "600 34px Hanken, system-ui, sans-serif";
    c.fillText(what, x, 666);
  });
  if (pig.naturalWidth) c.drawImage(pig, 170, 700, 740, 534);
  c.font = "600 32px Hanken, system-ui, sans-serif";
  c.fillText(`${YEAR}, from the Slopdex`, 75, 1296);
  c.textAlign = "right";
  c.fillText("slop.exuvia.run", 1005, 1296);
  c.textAlign = "left";
}
