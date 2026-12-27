-- how fast new repositories moved in their first 30 days, 2025 against 2026: excluding pre-2025 histories and flagged pages, whoever wrote them.
-- Both years up to the same month, the last one whose every project has had its 30 days.
-- key: year
with p as (
  select *, created_at at time zone 'UTC' as made from catalogue where label <> 'Older project' and suspected is null
),
full_months as (
  select max(month(m)) as last_month
  from (select unnest(generate_series(timestamp '2026-01-01', timestamp '2026-12-01', interval 1 month)) as m)
  where m + interval 1 month + interval 30 day <= (select min(read_at at time zone 'UTC') from p where year(made) = 2026)
)
select
  year(made) as year,
  max(last_month) as through_month,
  count(*) as how_many,
  round(100 * avg((commits_first_30_days >= 100)::int), 1) as over_100_commits_pct,
  round(100 * avg((coalesce(first_release_at between created_at and created_at + interval 30 day, false))::int), 1) as released_pct,
  count(*) filter (commits_first_30_days >= 1000) as over_1000_commits
from p cross join full_months
where year(made) in (2025, 2026) and month(made) <= last_month
group by 1
order by 1
