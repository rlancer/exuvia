-- How many passages of each company and year a cluster holds, so that a search
-- kept to one company looks in the nearest clusters that have any of it.
select cluster, ticker, sector, year, count(*) as passages
from vector_index
group by all
order by all
