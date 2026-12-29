-- Every complaint with what people said about it. A corrected cost wins over the estimate.
-- key: problem
select
  c.problem,
  c.messages,
  case when d.cost_is_set then d.cost else c.cost end as cost,
  coalesce(d.cost_is_set, false) as corrected,
  d.decision,
  d.note
from complaints c
left join decisions d using (problem)
order by cost desc
