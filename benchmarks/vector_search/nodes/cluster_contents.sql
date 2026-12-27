-- Pre-filter cluster membership summary, matching examples/sec_research/nodes/cluster_contents.sql.
select cluster, ticker, sector, year, count(*) as passages
from vector_index
group by all
order by all
