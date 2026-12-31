-- Every state and question, with how far to trust the answer. Starts from the list of states, so what nobody found shows as missing.
-- key: state, field
with asked as (
  select s.state, f.field, f.n
  from states s
  cross join (values ('effective_date', 1), ('threshold', 2), ('cure_days', 3)) f(field, n)
)
select
  a.state,
  a.field,
  case when c.value_is_set then c.value else f.value end as value,
  case
    when c.value_is_set then 'corrected'
    when f.value is null then 'missing'
    when f.quote_check = 'page did not open' then 'page did not open'
    when f.quote_check <> 'on the page' then 'quote not found'
    when j.verdict is null then 'not judged'
    when j.verdict = 'cannot tell' then 'not confirmed'
    when j.verdict <> 'supported' then 'disputed'
    else 'checked'
  end as status,
  f.value as found_value,
  j.better_value,
  j.why,
  f.quote,
  f.official,
  case when c.value_is_set and c.source is not null then c.source else f.url end as url,
  c.note,
  f.read_on
from asked a
left join findings f on f.state = a.state and f.field = a.field
-- a verdict on this very answer, not on the one before it
left join judged j on j.state = f.state and j.field = f.field and j.value = f.value and j.quote = f.quote
left join corrections c on c.state = a.state and c.field = a.field
order by a.state, a.n
