-- Candidates for the awards of This Year in Slop: the first ten of each, among projects created in the report's year that are AI-built or AI-heavy.
-- best_day_pct is how much of a project's stars came on one day: a lot can be a launch, or stars somebody bought.
-- Candidates and not winners: stars can be bought and labels can be wrong, so a person looks at each before it is named.
with year as (select max(year(created_at)) as y from catalogue where month(created_at) = 12 and day(created_at) > 15),
curves as (
  select repo, min(day) filter (total >= 1000) as day_1000, max(stars) as best_day, round(100 * max(stars) / sum(stars), 1) as best_day_pct
  from star_history group by repo
),
ours as (
  select c.*, c.stars / greatest(epoch(read_at - created_at) / 86400.0, 1) as stars_a_day,
    case when day_1000 is not null then date_diff('day', (created_at at time zone 'UTC')::date, day_1000::date) end as days_to_1000,
    best_day, best_day_pct
  from catalogue c cross join year left join curves using (repo)
  where label in ('AI-built', 'AI-heavy') and year(created_at) = y and not archived
),
entries as (
  select 1 as place, 'Most stars, AI-built' as award, repo, stars::double as score, 'stars' as unit from ours where label = 'AI-built'
  union all
  select 2, 'Fastest rising', repo, stars_a_day, 'stars a day since it was created' from ours where stars >= 1000
  union all
  select 2.5, 'Fastest to 1,000 stars', repo, -days_to_1000 + stars / 1e7, 'days' from ours where days_to_1000 >= 0
  union all
  select 2.7, 'Biggest single day', repo, best_day, 'stars in a day' from ours where best_day is not null
  union all
  select 3, 'Busiest first month', repo, commits_first_30_days, 'commits in 30 days' from ours where read_at >= created_at + interval 30 day
  union all
  select 4, 'Fastest first release', repo, -epoch(first_release_at - created_at), 'seconds' from ours where first_release_at > created_at and stars >= 500 and commits_first_30_days >= 20
  union all
  select 5, 'Most agents on one project', repo, len(agents) + stars / 1e7, 'agents' from ours where len(agents) > 1
  union all
  select 6, 'Most changes in mark status', repo, handoffs + stars / 1e7, 'changes in recent eligible commits' from ours where people <= 1 and handoffs > 1
  union all
  select 7, 'Most stars with one recent author', repo, stars, 'stars' from ours where people = 1 and commits_read >= 50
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
  repo, round(abs(e.score), 1) as score, e.unit, o.stars, o.forks, o.best_day_pct, o.label, o.marked_share, o.agents, o.language, o.created_at::date as created, o.description, o.url
from entries e join ours o using (repo)
qualify rank <= 10
order by e.place, rank
