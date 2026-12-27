-- The race to the most stars: week by week since 2025 began, the total of every AI-built or AI-heavy project that was ever among the first eight.
-- Of the stars each still has. `totals` has one number a week, the first on `first_day`, and the last week ends on `last_day`.
-- key: repo
with days as (
  select max(day)::date as last_day from star_history
),
weeks as (
  select unnest(generate_series(last_day - interval 7 day * (date_diff('day', date '2025-01-05', last_day) // 7), last_day, interval 7 day))::date as week
  from days
),
at_week as (
  select h.repo, w.week, max(h.total) as so_far
  from star_history h join weeks w on h.day::date <= w.week
  group by all
),
leaders as (
  select distinct repo from (select repo, row_number() over (partition by week order by so_far desc, repo) as place from at_week) where place <= 8
)
select
  repo, c.label = 'AI-built' as built,
  string_agg(coalesce(a.so_far, 0)::bigint::varchar, ' ' order by w.week) as totals,
  strftime(min(w.week), '%Y-%m-%d') as first_day,
  strftime(max(w.week), '%Y-%m-%d') as last_day
from leaders cross join weeks w left join at_week a using (repo, week) join catalogue c using (repo)
group by all
order by max(a.so_far) desc
