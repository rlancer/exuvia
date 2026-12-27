-- Compact corpus-wide term document frequency table over segmented postings (enables incremental IDF without rewriting segments).
select
    term,
    count(*)::bigint as df
from postings_segmented
group by term
order by term
