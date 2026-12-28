import type { Specimen } from "./data";
import { count, labelOf } from "./data";
import { hashOf } from "./pages";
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

/** The winners a person picked. One that has left the catalogue, as anybody may ask to, leaves this too. */
export function Awards({ all }: { all: Specimen[] | null }) {
  if (!all) return null;
  const found = (pick: Pick) => all.find((p) => p.repo === pick.repo);
  const top = found(picks.top);
  return (
    <section className="awards" id="awards">
      <div className="words">
        <h2>Observe the winners</h2>
        <p>Most sightings are counted. These were chosen, for being wonderful and not for being big. Each may call itself a Sloppy winner, and few creatures can.</p>
      </div>
      {top && (
        <article className="diamond">
          <div>
            <h3>{picks.top.award}</h3>
            <p className="winner">
              <Name pick={picks.top} />
            </p>
          </div>
          <div>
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
              <header>
                <h3>{c.name}</h3>
                <p>{c.about}</p>
              </header>
              {winner && (
                <div>
                  <p className="winner">
                    <Name pick={c.winner} />
                  </p>
                  <p>{c.winner.why}</p>
                  <Line p={winner} />
                </div>
              )}
              {runners.length > 0 && (
                <div className="runners">
                  <h4>{runners.length > 1 ? "Runners-up" : "Runner-up"}</h4>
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
      <p className="note">Picked by hand from the AI-built and AI-heavy projects created in {picks.year}. We went by what each project says and shows of itself, and did not test them. It is a matter of taste, not a ranking.</p>
    </section>
  );
}
