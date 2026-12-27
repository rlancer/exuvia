-- Forty projects to check by hand, ten of each label, each with three of its commits.
with picked as (
  select *
  from projects
  where label in ('AI-built', 'AI-heavy', 'Some AI', 'No marks')
  qualify row_number() over (partition by label order by md5(repo_id)) <= 10
),
shown as (
  select repo_id, kind, marked_in, subject
  from history.commits
  where kind in ('agent', 'unmarked')
  qualify row_number() over (partition by repo_id order by md5(sha)) <= 3
)
select
  p.label, p.repo, p.stars, p.commits_read, p.marked_share, p.agents, p.pr_agents, p.branch_agents, p.agent_files, p.description,
  list(s.kind || coalesce(' (' || s.marked_in || ')', '') || ': ' || s.subject) as commits
from picked p
join shown s using (repo_id)
group by all
order by p.label, p.repo
