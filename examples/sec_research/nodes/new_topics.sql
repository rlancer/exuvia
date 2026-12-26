-- Topics the reports raise that no theme covers: candidates for data/themes.csv.
-- The model words them freely, so near-duplicates are rows of their own.
select lower(theme) as topic, count(distinct ticker) as companies, min(year) as first_year, max(year) as last_year,
    list(distinct ticker order by ticker) as tickers, arg_max(quote, filed_date) as latest_quote
from readings semi join filing_list using (accession)
where kind = 'new topic'
group by lower(theme)
order by companies desc, last_year desc, topic
