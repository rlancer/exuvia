-- Candidates for the awards of This Year in Slop: the first ten of each, among projects created in the report's year that are AI-built or AI-heavy.
-- The fastest to 1,000 stars needs tools/stars.py, and has no candidates without it.
-- Candidates and not winners: stars can be bought and labels can be wrong, so a person looks at each before it is named.
with year as (select max(year(created_at)) as y from catalogue where month(created_at) = 12 and day(created_at) > 15),
ours as (
  select c.*, stars / greatest(date_diff('hour', created_at, read_at) / 24.0, 1) as stars_a_day,
    date_diff('minute', created_at, thousandth_star_at) / 1440.0 as days_to_1000
  from catalogue c, year
  where label in ('AI-built', 'AI-heavy') and year(created_at) = y and not archived
),
entries as (
  select 1 as place, 'Most stars, AI-built' as award, repo, stars::double as score, 'stars' as unit from ours where label = 'AI-built'
  union all
  select 2, 'Fastest rising', repo, stars_a_day, 'stars a day since it was created' from ours where stars >= 1000
  union all
  select 2.5, 'Fastest to 1,000 stars', repo, -days_to_1000, 'days' from ours where days_to_1000 > 0
  union all
  select 3, 'Busiest first month', repo, commits_first_30_days, 'commits in 30 days' from ours
  union all
  select 4, 'Fastest first release', repo, -days_to_release * 24, 'hours' from ours where days_to_release > 0 and stars >= 500 and commits_first_30_days >= 20
  union all
  select 5, 'Most agents on one project', repo, len(agents) + stars / 1e7, 'agents' from ours where len(agents) > 1
  union all
  select 6, 'Best back-and-forth', repo, handoffs + stars / 1e7, 'handoffs in 100 commits' from ours where people <= 1 and handoffs > 1
  union all
  select 7, 'Biggest one-person project', repo, stars, 'stars' from ours where people <= 1 and commits_read >= 50
  union all
  select 8, 'Biggest rewrite', repo, o.stars, 'stars' from ours o semi join rewrites_found using (repo)
  union all
  -- Few stars, though it has everything a cared-for project has and people build on it.
  select 9, 'Hidden gem', repo, forks + releases / 1e4, 'forks'
  from ours
  where stars between 50 and 200 and releases >= 5 and license is not null and homepage is not null and active_days >= 15
    and pushed_at > (select max(read_at) from catalogue) - interval 14 day
)
select e.place, e.award, row_number() over (partition by e.place order by e.score desc, repo) as rank,
  repo, round(abs(e.score), 1) as score, e.unit, o.stars, o.forks, o.label, o.marked_share, o.agents, o.language, o.created_at::date as created, o.description, o.url
from entries e join ours o using (repo)
qualify rank <= 10
order by e.place, rank
