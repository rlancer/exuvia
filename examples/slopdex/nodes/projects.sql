-- Every sampled project with its label: AI-built when agents marked at least 80% of 10 or more commits, AI-heavy from 50%.
-- key: repo_id
-- A project with commits from before 2025 is an older one in a new repository, and gets no label of its own.
-- Merges and routine bots (Dependabot and the like) are left out of the share.
with work as (
  select *, lag(kind) over (partition by repo_id order by newest desc) as before
  from history.commits
  where kind in ('agent', 'unmarked')
),
counted as (
  select
    repo_id,
    count(*) as commits_read,
    count(*) filter (kind = 'agent') as commits_marked,
    count(distinct committed_at::date) as active_days,
    date_diff('day', min(committed_at), max(committed_at)) + 1 as span_days,
    count(*) filter (before <> kind) as handoffs
  from work
  group by repo_id
),
used as (
  select repo_id, list(agent order by n desc, agent) as agents
  from (
    select repo_id, agent, count(*) as n
    from (select repo_id, unnest(agents) as agent from history.commits where kind = 'agent')
    group by all
  )
  group by repo_id
)
select
  p.repo_id,
  p.repo,
  'https://github.com/' || p.repo as url,
  p.year,
  p.stars_band,
  p.window_id,
  p.stars,
  p.created_at,
  h.* exclude (repo_id),
  coalesce(c.commits_read, 0) as commits_read,
  coalesce(c.commits_marked, 0) as commits_marked,
  round(c.commits_marked / c.commits_read, 3) as marked_share,
  case
    when h.commits_before_2025 > 0 then 'Older project'
    when coalesce(c.commits_read, 0) < 10 then 'Too few commits'
    when c.commits_marked / c.commits_read >= 0.8 then 'AI-built'
    when c.commits_marked / c.commits_read >= 0.5 then 'AI-heavy'
    when c.commits_marked > 0 then 'Some AI'
    else 'No marks'
  end as label,
  coalesce(u.agents, []) as agents,
  round(c.commits_read / c.active_days, 1) as commits_per_active_day,
  c.active_days,
  c.span_days,
  c.handoffs,
  case when h.first_release_at >= p.created_at then epoch(h.first_release_at - p.created_at) / 86400.0 end as days_to_release
from pool.repos p
join history.repos h using (repo_id)
left join counted c using (repo_id)
left join used u using (repo_id)
order by p.stars desc
