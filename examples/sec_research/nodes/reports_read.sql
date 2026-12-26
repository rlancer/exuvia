-- The filings in the list that a model has read: one not read yet says nothing about any theme.
-- key: accession
select accession, ticker, company, sector, filed_date, year, url
from filing_list semi join (from readings where kind = 'read') using (accession)
order by filed_date, ticker
