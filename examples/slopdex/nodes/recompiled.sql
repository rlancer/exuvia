-- New repositories that say they recompile or decompile something, by the month they were created. Nearly all are video games.
-- By what the description says, so it is approximate. `marked` are those with an agent's mark on any commit that was read.
-- key: month
with months as (
  select distinct strftime(created_at at time zone 'UTC', '%Y-%m') as month from catalogue
),
found as (
  select strftime(created_at at time zone 'UTC', '%Y-%m') as month, label
  from catalogue
  where regexp_matches(description, '(?i)\b(re-?comp|decomp)(ile|iled|iling|ilation)?\b') and suspected is null
)
select month, count(label) as how_many, count(*) filter (label in ('AI-built', 'AI-heavy', 'Some AI')) as marked
from months left join found using (month)
group by 1
order by 1
