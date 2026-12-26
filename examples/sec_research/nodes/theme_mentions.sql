-- What each company's risk factors say about each theme, with the sentence that says it.
-- Only filings still in the list, although earlier readings stay stored.
-- key: accession, theme
select accession, ticker, company, sector, filed_date::date as filed_date, year, theme, weight, summary, quote
from readings semi join filing_list using (accession)
where kind = 'theme'
order by theme, filed_date, ticker
