-- What each company's risk factors say about each theme, with the sentence that says it.
-- Only filings still in the list, although earlier readings stay stored.
-- key: accession, theme
select r.accession, r.ticker, r.company, r.sector, r.filed_date::date as filed_date, r.year, r.theme, r.weight,
    r.summary, r.quote, f.url
from readings r join filing_list f using (accession)
where kind = 'theme'
order by r.theme, r.filed_date, r.ticker
