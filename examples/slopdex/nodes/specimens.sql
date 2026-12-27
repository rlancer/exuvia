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
  commits, commits_read, commits_marked,
  case when read_at >= created_at + interval 30 day then early_read end as early_read,
  case when read_at >= created_at + interval 30 day then early_marked end as early_marked,
  prs_read, array_to_string(pr_agents, ', ') as pr_agents,
  array_to_string(branch_agents, ', ') as branch_agents,
  array_to_string(agent_files, ', ') as setup_files,
  commits_first_30_days as first_month,
  floor(100.0 * commits_marked / commits_read)::int as marked_pct,
  people,
  handoffs,
  releases,
  days_to_release,
  archived,
  case when length(description) > 180 then trim(left(description, 177)) || '…' else coalesce(description, '') end as about
from catalogue
where label in ('AI-built', 'AI-heavy') and suspected is null and url = 'https://github.com/' || repo
order by stars desc, repo
