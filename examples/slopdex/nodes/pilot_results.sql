-- How many projects of each creation year and star band qualify, and about how many that makes on all of GitHub.
-- margin is the 95% sampling error of ai_built_pct, in points.
with counted as (
  select
    year,
    stars_band,
    count(*) as read,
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
  round(196 * sqrt(ai_built / read * (1 - ai_built / read) / read), 1) as margin,
  round(s.population * ai_built / read)::bigint as ai_built_estimate,
  round(s.population * (ai_built + ai_heavy) / read)::bigint as built_or_heavy_estimate
from pool.strata s
left join counted c using (year, stars_band)
order by s.year, s.stars_band
