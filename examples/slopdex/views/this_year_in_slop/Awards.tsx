import { useEffect, useRef, useState } from "react";
import type { Specimen } from "./data";
import { count, labelOf } from "./data";
import { hashOf } from "./pages";
import { Trophy } from "./Pig";
import type { Pick } from "./picks";
import { picks } from "./picks";

function Name({ pick }: { pick: Pick }) {
  return <a href={hashOf({ at: "project", repo: pick.repo })}>{pick.name}</a>;
}

function Line({ p }: { p: Specimen }) {
  return (
    <p className="by">
      {p.repo.split("/")[0]}, {count(p.stars)} stars, {labelOf(p)}
    </p>
  );
}

/** Gold paper, thrown once, when the first winner comes into view. */
function Confetti() {
  return (
    <div className="confetti" aria-hidden="true">
      {Array.from({ length: 44 }, (_, i) => (
        <i key={i} style={{ left: `${(i * 61.8) % 100}%`, animationDelay: `${(i * 0.37) % 2.2}s`, animationDuration: `${3.4 + ((i * 0.53) % 2)}s` }} />
      ))}
    </div>
  );
}

/** The winners a person picked. One that has left the catalogue, as anybody may ask to, leaves this too. */
export function Awards({ all }: { all: Specimen[] | null }) {
  const stage = useRef<HTMLElement>(null);
  const [on, setOn] = useState(false);
  useEffect(() => {
    if (!stage.current) return;
    const seen = new IntersectionObserver(([e]) => {
      if (!e.isIntersecting) return;
      setOn(true);
      seen.disconnect();
    }, { threshold: 0.4 });
    seen.observe(stage.current);
    return () => seen.disconnect();
  }, [all]);
  if (!all) return null;
  const found = (pick: Pick) => all.find((p) => p.repo === pick.repo);
  const top = found(picks.top);
  return (
    <section className="awards" id="awards">
      {top && (
        <article className="stage" ref={stage}>
          <i className="beam" aria-hidden="true" />
          <i className="beam other" aria-hidden="true" />
          {on && <Confetti />}
          <Trophy />
          <div>
            <h2>
              And the Sloppy for <span>{picks.top.award}</span> goes to
            </h2>
            <p className="winner">
              <Name pick={picks.top} />
            </p>
            <p>{picks.top.why}</p>
            <Line p={top} />
          </div>
        </article>
      )}
      <div className="categories">
        {picks.categories.map((c) => {
          const winner = found(c.winner);
          const runners = c.runners.filter(found);
          if (!winner && !runners.length) return null;
          return (
            <article key={c.name}>
              <Trophy small />
              <div>
                <h3>
                  {c.name} <span>{c.about}</span>
                </h3>
                {winner && (
                  <>
                    <p className="winner">
                      <Name pick={c.winner} />
                    </p>
                    <p>{c.winner.why}</p>
                    <Line p={winner} />
                  </>
                )}
              </div>
              {runners.length > 0 && (
                <div className="runners">
                  <h4>{runners.length > 1 ? "Runners-up" : "Runner-up"}, clapping politely</h4>
                  <ul>
                    {runners.map((r) => (
                      <li key={r.repo}>
                        <Name pick={r} /> {r.why}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </article>
          );
        })}
      </div>
      <p className="note">Picked by hand from the AI-built and AI-heavy projects created in {picks.year}, for being wonderful and not for being big. They are for independent makers, so a company’s own projects are left out. We went by what each project says and shows of itself, and did not test them. It is a matter of taste, not a ranking.</p>
    </section>
  );
}
