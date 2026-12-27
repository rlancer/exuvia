-- What the web app's cards show: every AI-built and AI-heavy project, most stars first.
-- Only projects with one of those two labels, so no suspected malware, and only ones whose address is their name on GitHub: the browser makes the link from it.
-- key: repo
select
  repo,
  label = 'AI-built' as built,
  stars, forks,
  coalesce(language, '') as language,
  strftime(created_at at time zone 'UTC', '%Y-%m-%d') as created,
  array_to_string(agents, ', ') as agents,
  commits,
  commits_first_30_days as first_month,
  round(100 * marked_share)::int as marked_pct,
  people,
  handoffs,
  releases,
  round(days_to_release, 1) as days_to_release,
  archived,
  case when length(description) > 180 then trim(left(description, 177)) || '…' else coalesce(description, '') end as about
from catalogue
where label in ('AI-built', 'AI-heavy') and suspected is null and url = 'https://github.com/' || repo
order by stars desc, repo
