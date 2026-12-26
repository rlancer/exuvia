-- For each theme and year: how many of the companies whose report was read raise it as a real
-- exposure (weight 2 or 3), and for how many it is a risk of their own (weight 3).
-- Shares of companies, not mentions, so a longer report does not make a trend.
-- key: theme, year
with filed as (
    select year, count(distinct ticker) as companies_filed
    from readings semi join filing_list using (accession)
    where kind = 'read' group by year
), counted as (
    select theme, year,
        count(distinct ticker) filter (weight >= 2) as companies,
        count(distinct ticker) filter (weight = 3) as companies_own_risk
    from theme_mentions group by theme, year
)
select t.theme, f.year, f.companies_filed,
    coalesce(c.companies, 0) as companies,
    coalesce(c.companies_own_risk, 0) as companies_own_risk,
    companies / f.companies_filed as share,
    companies_own_risk / f.companies_filed as share_own_risk
from themes t cross join filed f left join counted c on c.theme = t.theme and c.year = f.year
order by t.theme, f.year
