-- The languages of AI-built and AI-heavy projects, as a share of those that have one, by the year they were created.
-- key: language
with ours as (
  select language, year(created_at at time zone 'UTC') as year from catalogue where label in ('AI-built', 'AI-heavy') and language is not null
)
select language,
  round(100 * count(*) filter (year = 2025) / (select count(*) from ours where year = 2025), 1) as pct_2025,
  round(100 * count(*) filter (year = 2026) / (select count(*) from ours where year = 2026), 1) as pct_2026
from ours
group by 1
order by pct_2026 desc, language
limit 8
