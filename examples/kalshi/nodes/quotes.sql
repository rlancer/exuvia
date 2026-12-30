-- Each market's price on the hour beside how it came out. The price is halfway between bid and ask.
-- Hours with more than 10 cents between the two are left out: nobody agreed on a price then.
select
    p.ticker,
    m.event,
    p.hours_left,
    (p.bid + p.ask) / 2 as price,
    m.happened::int as happened
from prices p
join settled_markets m using (ticker)
where p.ask > 0 and p.ask - p.bid <= 0.10 + 1e-9
