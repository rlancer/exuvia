-- Every World Cup match with who scored, and how likely its result looked beforehand: the lowest `winner_expected` are the great upsets.
-- attach: soccer = soccer
-- key: match_id
with goals as (
    select
        cast(date as date) as match_date, home_team, away_team, team,
        string_agg(
            scorer || ' ' || coalesce(try_cast(minute as integer) || '''', '') ||
            case when cast(own_goal as boolean) then ' (own goal)' when cast(penalty as boolean) then ' (pen)' else '' end,
            ', ' order by try_cast(minute as integer)) as scorers
    from soccer.intl.goalscorers
    group by all
)
select
    m.match_id, m.match_date, m.year, m.home_team, m.away_team, m.home_score, m.away_score,
    m.city, m.country, m.shootout_winner,
    r.home_before, r.away_before,
    case when m.home_score > m.away_score then m.home_team when m.home_score < m.away_score then m.away_team end as winner,
    -- The share of the points the ratings gave the winner beforehand: 0.5 is an even match.
    case when m.home_score > m.away_score then r.home_expected when m.home_score < m.away_score then round(1 - r.home_expected, 4) end as winner_expected,
    h.scorers as home_scorers,
    a.scorers as away_scorers
from matches m
join ratings r using (match_id)
left join goals h on h.match_date = m.match_date and h.home_team = m.home_team and h.away_team = m.away_team and h.team = m.home_team
left join goals a on a.match_date = m.match_date and a.home_team = m.home_team and a.away_team = m.away_team and a.team = m.away_team
where m.tournament = 'FIFA World Cup'
order by m.match_id
