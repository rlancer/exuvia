-- How many AI-built and AI-heavy projects had 1,000 stars by calendar day 7 (creation is day 0), by the year they were created.
-- key: year
with reached as (
  select repo, min(day)::date as day_1000 from star_history where total >= 1000 group by repo
)
select year(created_at at time zone 'UTC') as year, count(*) as reached_1000,
  count(*) filter (date_diff('day', (created_at at time zone 'UTC')::date, day_1000) between 0 and 7) as within_a_week
from reached join catalogue using (repo)
group by 1
order by 1
