-- The stars of each AI-built or AI-heavy project with 1,000 or more, a week apart, for its page.
-- `totals` ends on `last_day`, and each number before is seven days earlier. Of the stars each still has.
-- key: repo
with ends as (
  select repo, min(day)::date as first_day, max(max(day)::date) over () as last_day from star_history group by repo
),
weeks as (
  select repo, last_day, unnest(generate_series(last_day - interval 7 day * (date_diff('day', first_day, last_day) // 7), last_day, interval 7 day))::date as week
  from ends
)
select w.repo, string_agg(h.total::bigint::varchar, ' ' order by w.week) as totals, strftime(any_value(w.last_day), '%Y-%m-%d') as last_day
from weeks w asof join (select repo, day::date as day, total from star_history) h on w.repo = h.repo and w.week >= h.day
semi join specimens s on s.repo = w.repo
group by w.repo
order by w.repo
