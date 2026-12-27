-- How many projects of each creation year and star band qualify, and about how many that makes on all of GitHub.
-- Wilson bounds describe independent binomial draws only. The window sample
-- can cluster projects, so these are diagnostics, not design-based intervals.
with counted as (
  select
    year,
    stars_band,
    count(*) as read,
    count(distinct window_id) as windows_read,
    count(*) filter (label = 'AI-built') as ai_built,
    count(*) filter (label = 'AI-heavy') as ai_heavy,
    count(*) filter (label = 'Some AI') as some_ai,
    count(*) filter (label = 'No marks') as no_marks,
    count(*) filter (label = 'Older project') as older,
    count(*) filter (label = 'Too few commits') as too_few,
    count(*) filter (label = 'No marks' and len(agent_files) > 0) as no_marks_but_agent_files
  from projects
  group by year, stars_band
)
select
  s.year,
  s.stars_band,
  s.population,
  c.* exclude (year, stars_band),
  round(100 * ai_built / read, 1) as ai_built_pct,
  round(100 * (ai_built + 1.9208 - 1.96 * sqrt(ai_built * (1 - ai_built / read) + 0.9604)) / (read + 3.8416), 1) as binomial_low_pct,
  round(100 * (ai_built + 1.9208 + 1.96 * sqrt(ai_built * (1 - ai_built / read) + 0.9604)) / (read + 3.8416), 1) as binomial_high_pct,
  round(s.population * ai_built / read)::bigint as ai_built_estimate,
  round(s.population * (ai_built + ai_heavy) / read)::bigint as built_or_heavy_estimate
from pool.strata s
left join counted c using (year, stars_band)
order by s.year, s.stars_band
