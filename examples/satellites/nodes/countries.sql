-- Satellites by the country or organization that owns them: how many were launched, how many are still up, and the first.
-- key: state
-- chart: {"title": "Who has launched the most satellites", "transform": [{"filter": "datum.launched >= 100"}], "mark": {"type": "bar", "color": "#1f2f9e"}, "encoding": {"y": {"field": "country", "type": "nominal", "sort": "-x", "title": null}, "x": {"field": "launched", "type": "quantitative", "scale": {"type": "log"}, "title": "Satellites launched (log scale)"}}}
with names(state, country) as (
    values
    ('US', 'United States'), ('SU', 'Soviet Union'), ('CN', 'China'), ('RU', 'Russia'), ('UK', 'United Kingdom'), ('J', 'Japan'), ('F', 'France'),
    ('D', 'Germany'), ('IN', 'India'), ('I', 'Italy'), ('CA', 'Canada'), ('KR', 'South Korea'), ('L', 'Luxembourg'), ('E', 'Spain'),
    ('I-ESA', 'European Space Agency'), ('AU', 'Australia'), ('TR', 'Türkiye'), ('IL', 'Israel'), ('UY', 'Uruguay'), ('FI', 'Finland'),
    ('TW', 'Taiwan'), ('BR', 'Brazil'), ('I-EU', 'European Union'), ('UAE', 'United Arab Emirates'), ('SG', 'Singapore'), ('NL', 'Netherlands'),
    ('PL', 'Poland'), ('GR', 'Greece'), ('CH', 'Switzerland'), ('NZ', 'New Zealand'), ('ID', 'Indonesia'), ('N', 'Norway'), ('MX', 'Mexico'),
    ('AR', 'Argentina'), ('IR', 'Iran'), ('S', 'Sweden'), ('HK', 'Hong Kong'), ('HKUK', 'Hong Kong (British)'), ('SA', 'Saudi Arabia'), ('T', 'Thailand'), ('DK', 'Denmark'),
    ('I-EUM', 'EUMETSAT'), ('MY', 'Malaysia'), ('P', 'Portugal'), ('CZ', 'Czech Republic'), ('B', 'Belgium'), ('EG', 'Egypt'), ('I-ARAB', 'Arabsat'),
    ('PK', 'Pakistan'), ('MN', 'Mongolia'), ('UA', 'Ukraine'), ('I-INT', 'Intelsat (intergovernmental)'), ('I-ESRO', 'European Space Research Organization'),
    ('HU', 'Hungary'), ('LT', 'Lithuania'), ('BG', 'Bulgaria'), ('ZA', 'South Africa'), ('PH', 'Philippines'), ('KZ', 'Kazakhstan'), ('CL', 'Chile'),
    ('VN', 'Vietnam'), ('DZ', 'Algeria'), ('KP', 'North Korea'), ('AT', 'Austria'), ('RW', 'Rwanda'), ('I-NATO', 'NATO'), ('NG', 'Nigeria'),
    ('BY', 'Belarus'), ('MA', 'Morocco'), ('SK', 'Slovakia'), ('PE', 'Peru'), ('RO', 'Romania'), ('NP', 'Nepal'), ('EC', 'Ecuador'), ('AZ', 'Azerbaijan'),
    ('SI', 'Slovenia'), ('CYM', 'Cayman Islands'), ('QA', 'Qatar'), ('KW', 'Kuwait'), ('MC', 'Monaco'), ('CO', 'Colombia'), ('GI', 'Gibraltar'),
    ('VE', 'Venezuela'), ('EE', 'Estonia'), ('IE', 'Ireland'), ('KE', 'Kenya'), ('ZW', 'Zimbabwe'), ('CSSR', 'Czechoslovakia'), ('CSFR', 'Czechoslovakia (1990–92)'),
    ('PR', 'Puerto Rico'), ('I-RASC', 'RASCOM'), ('AO', 'Angola'), ('AM', 'Armenia'), ('BD', 'Bangladesh'), ('TN', 'Tunisia'), ('BT', 'Bhutan'),
    ('PY', 'Paraguay'), ('DJ', 'Djibouti'), ('ET', 'Ethiopia'), ('BM', 'Bermuda'), ('ME', 'Montenegro'), ('GT', 'Guatemala'), ('SD', 'Sudan'),
    ('UG', 'Uganda'), ('TO', 'Tonga'), ('GH', 'Ghana'), ('OM', 'Oman'), ('HR', 'Croatia'), ('MD', 'Moldova'), ('LV', 'Latvia'), ('LK', 'Sri Lanka'),
    ('JO', 'Jordan'), ('CR', 'Costa Rica'), ('MU', 'Mauritius'), ('BH', 'Bahrain'), ('MYM', 'Myanmar'), ('PG', 'Papua New Guinea'),
    ('SB', 'Solomon Islands'), ('SN', 'Senegal'), ('BO', 'Bolivia'), ('BW', 'Botswana'), ('LA', 'Laos'), ('ESIB', 'Balearic Islands (Spain)'), ('UNK', 'Unknown')
)
select
    o.state,
    -- A code that is new to the catalog stands for itself until it is named above.
    coalesce(any_value(n.country), o.state) as country,
    cast(count(*) filter (kind = 'satellite') as integer) as launched,
    cast(count(*) filter (kind = 'satellite' and fate = 'up') as integer) as still_up,
    cast(count(*) filter (fate = 'up') as integer) as objects_up,
    min(launch_date) filter (kind = 'satellite') as first_launch
from objects o
left join names n on n.state = o.state
group by o.state
order by launched desc, o.state
