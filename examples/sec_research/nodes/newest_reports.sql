-- The risk factors in each company's newest 10-K, as passages: what the public page searches.
-- key: passage_id
select passage_id, company, sector, filed_date::date as filed_date, url, text
from passages
where part = 'Risk factors'
qualify accession = first_value(accession) over (partition by ticker order by filed_date desc, accession desc)
order by company, passage_id
