-- key: month, bank, measure
-- What each bank forecast, as MNI's tables of bank previews print it. Kept by hand in data/forecasts.csv.
select month, released::date as released, published::date as published, bank, measure, forecast::double as forecast, source
from read_csv('data/forecasts.csv', all_varchar = true)
