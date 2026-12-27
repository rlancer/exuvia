-- Which agents marked commits in the sample: how many projects and commits, and where the mark was.
-- A count of the sample, not a ranking of agents: some mark every commit by default and some never do.
select
  agent,
  count(distinct repo_id) as projects,
  count(*) as commits,
  count(*) filter (source = 'author') as as_author,
  count(*) filter (source = 'trailer') as in_trailer,
  count(*) filter (source = 'message') as in_message
from (select repo_id, unnest(agent_sources) as source, unnest(agents) as agent from history.commits where kind = 'agent')
group by agent
order by projects desc, agent
