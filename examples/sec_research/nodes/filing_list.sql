-- The 10-Ks to read: one row per filing, with the company it is for.
-- Both lists are files people edit; tools/find_filings.py adds new filings.
-- key: accession
select f.accession, c.ticker, c.company, c.sector, c.cik,
    f.filed_date::date as filed_date,
    year(f.filed_date::date) as year,
    strptime(f.period::varchar, '%Y%m%d')::date as period_end,
    f.path
from read_csv('data/filings.csv') f
join read_csv('data/companies.csv') c using (ticker)
order by filed_date, ticker
