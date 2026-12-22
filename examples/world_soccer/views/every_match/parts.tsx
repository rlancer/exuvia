import type { Archive, TeamFacts } from "./data";
import { count, dateOf, dateText, scoreText } from "./data";
import { inkOn, shirt } from "./shirts";

/** A team's name in its shirt. */
export function Plate({ team }: { team: string }) {
  const [main, trim] = shirt(team);
  return (
    <span className="plate" style={{ background: main, color: inkOn(main), boxShadow: `inset 0 -0.14em ${trim}` }}>
      {team}
    </span>
  );
}

/** One team's record in a few lines. */
export function Facts({ r, facts }: { r: Archive; facts: TeamFacts }) {
  const { row, upset, rival } = facts;
  return (
    <ul className="facts">
      <li>
        <b>{count(row.played)}</b> {row.played === 1 ? "match" : "matches"}: {count(row.won)} won, {count(row.drawn)} drawn, {count(row.lost)} lost
      </li>
      <li>
        {row.rank ? (
          <>
            <b>No. {row.rank}</b> in the world now
          </>
        ) : (
          <>
            Last rated <b>{count(Math.round(facts.now))}</b>
          </>
        )}
        {row.best_rating ? `, at its best on ${dateText(row.best_date!)}` : ""}
      </li>
      {upset && (
        <li>
          Biggest upset win: <b>{scoreText(r, upset.match)}</b>, {dateOf(r.day[upset.match]).slice(-4)}
        </li>
      )}
      <li>
        Most played: <b>{rival.team}</b>, {rival.played} times ({rival.won} won, {rival.drawn} drawn, {rival.lost} lost)
      </li>
    </ul>
  );
}
