-- Which agents marked commits in the sample: how many projects and commits, and where the mark was.
-- A count of the sample, not a ranking of agents: some mark every commit by default and some never do.
select
  agent,
  count(distinct repo_id) as projects,
  count(*) as commits,
  count(*) filter (marked_in like '%author%') as as_author,
  count(*) filter (marked_in like '%trailer%') as in_trailer,
  count(*) filter (marked_in like '%message%') as in_message
from (select repo_id, marked_in, unnest(agents) as agent from history.commits where kind = 'agent')
group by agent
order by projects desc, agent
