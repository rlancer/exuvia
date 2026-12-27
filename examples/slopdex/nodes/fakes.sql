-- How much of the newest month's catalogue is suspected malware, and of all of it. A suspicion, not proof: lib/suspects.py says what makes one.
-- key: month
with newest as (
  select strftime(max(created_at) at time zone 'UTC', '%Y-%m') as month from catalogue
)
select n.month,
  count(*) filter (strftime(created_at at time zone 'UTC', '%Y-%m') = n.month) as how_many,
  count(*) filter (strftime(created_at at time zone 'UTC', '%Y-%m') = n.month and suspected is not null) as suspects,
  count(*) filter (strftime(created_at at time zone 'UTC', '%Y-%m') = n.month and stars >= 100) as how_many_100,
  count(*) filter (strftime(created_at at time zone 'UTC', '%Y-%m') = n.month and stars >= 100 and suspected is not null) as suspects_100,
  count(*) filter (suspected is not null) as suspects_all,
  count(*) filter (suspected is not null and forks = 0) as without_forks
from catalogue cross join newest n
group by 1
