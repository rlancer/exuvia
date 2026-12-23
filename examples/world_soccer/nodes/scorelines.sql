-- How often each final score has happened, decade by decade.
-- key: decade, home_score, away_score
-- chart: {"title": "Goals per match, by decade", "transform": [{"calculate": "(datum.home_score + datum.away_score) * datum.matches", "as": "goals"}, {"aggregate": [{"op": "sum", "field": "goals", "as": "goals"}, {"op": "sum", "field": "matches", "as": "matches"}], "groupby": ["decade"]}, {"calculate": "datum.goals / datum.matches", "as": "per_match"}], "mark": {"type": "line", "point": true, "color": "#1d6b3c"}, "encoding": {"x": {"field": "decade", "type": "quantitative", "axis": {"format": "d"}, "title": null}, "y": {"field": "per_match", "type": "quantitative", "scale": {"zero": true}, "title": "Goals per match"}}}
select
    cast(year // 10 * 10 as integer) as decade,
    home_score, away_score,
    cast(count(*) as integer) as matches
from matches
group by all
order by all
