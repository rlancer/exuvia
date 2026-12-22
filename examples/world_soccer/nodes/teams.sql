-- Each national team's whole record: matches, results, goals, its rating now and at its best.
-- key: team
-- chart: {"title": "The 20 highest-rated teams now", "transform": [{"filter": "datum.rank <= 20"}], "mark": {"type": "bar", "color": "#1d6b3c"}, "encoding": {"y": {"field": "team", "type": "nominal", "sort": "-x", "title": null}, "x": {"field": "rating", "type": "quantitative", "scale": {"zero": false}, "title": "Rating"}}}
with sides as (
    select match_id, m.match_date, m.home_team as team, home_score as scored, away_score as conceded,
           home_after as rating, home_played as nth
    from matches m join ratings r using (match_id)
    union all
    select match_id, m.match_date, m.away_team, away_score, home_score, away_after, away_played
    from matches m join ratings r using (match_id)
),
records as (
    select
        team,
        cast(count(*) as integer) as played,
        cast(count(*) filter (scored > conceded) as integer) as won,
        cast(count(*) filter (scored = conceded) as integer) as drawn,
        cast(count(*) filter (scored < conceded) as integer) as lost,
        cast(sum(scored) as integer) as goals_for,
        cast(sum(conceded) as integer) as goals_against,
        min(match_date) as first_match,
        max(match_date) as last_match,
        arg_max(rating, match_id) as rating,
        max(rating) filter (nth >= 10) as best_rating,
        arg_max(match_date, rating) filter (nth >= 10) as best_date
    from sides
    group by team
)
select
    *,
    -- Ranked among teams that have played lately: a side that no longer exists keeps its last rating.
    case when last_match >= (select max(match_date) from matches) - interval 4 year and played >= 30
         then cast(rank() over (
             partition by last_match >= (select max(match_date) from matches) - interval 4 year and played >= 30
             order by rating desc) as integer)
    end as rank
from records
order by team
