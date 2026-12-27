-- New repositories by the month they were created, and how many of them are AI-built or AI-heavy.
-- The newest months are short: a project is here once it has 50 stars, and theirs have had less time to get them.
-- key: month
select
  strftime(created_at at time zone 'UTC', '%Y-%m') as month,
  count(*) filter (label = 'AI-built') as ai_built,
  count(*) filter (label = 'AI-heavy') as ai_heavy,
  count(*) as how_many,
  strftime(max(max(read_at)) over () at time zone 'UTC', '%Y-%m-%d') as read_on
from catalogue
group by 1
order by 1
