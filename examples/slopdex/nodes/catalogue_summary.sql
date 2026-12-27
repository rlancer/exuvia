-- The catalogue by year of creation and label: how many projects, and how they moved.
with counted as (
  select
    year(created_at) as year,
    label,
    count(*) as how_many,
    median(stars)::int as median_stars,
    median(commits_first_30_days)::int as median_commits_first_30_days,
    round(100 * avg((commits_first_30_days >= 100)::int), 1) as over_100_in_30_days_pct,
    round(100 * avg((coalesce(days_to_release, 999) <= 30)::int), 1) as released_in_30_days_pct,
    round(100 * avg((people <= 1)::int), 1) as solo_pct
  from catalogue
  group by all
)
select
  year, label, how_many,
  round(100 * how_many / sum(how_many) over (partition by year), 1) as pct_of_year,
  * exclude (year, label, how_many)
from counted
order by year, how_many desc
