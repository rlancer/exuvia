-- Every men's full international played since 1872, in order, with the winner of its shootout if it had one.
-- attach: soccer = soccer
-- key: match_id
-- schedule: 0 6 * * 1
-- chart: {"title": "Matches played per year", "mark": {"type": "area", "color": "#1d6b3c"}, "encoding": {"x": {"field": "year", "type": "quantitative", "axis": {"format": "d"}, "title": null}, "y": {"aggregate": "count", "type": "quantitative", "title": "Matches"}}}
with played as (
    select
        cast(date as date) as match_date,
        home_team, away_team,
        -- A fixture is listed before it is played, with NA for its score.
        try_cast(home_score as integer) as home_score,
        try_cast(away_score as integer) as away_score,
        tournament, city, country,
        cast(neutral as boolean) as neutral
    from soccer.intl.results
    where try_cast(home_score as integer) is not null and try_cast(away_score as integer) is not null
),
shootouts as (
    select cast(date as date) as match_date, home_team, away_team, any_value(winner) as winner
    from soccer.intl.shootouts
    group by all
)
select
    cast(row_number() over (order by p.match_date, p.home_team, p.away_team, p.city, p.home_score) as integer) as match_id,
    p.match_date,
    cast(year(p.match_date) as integer) as year,
    p.home_team, p.away_team, p.home_score, p.away_score,
    p.tournament, p.city, p.country, p.neutral,
    s.winner as shootout_winner
from played p
left join shootouts s using (match_date, home_team, away_team)
order by match_id
