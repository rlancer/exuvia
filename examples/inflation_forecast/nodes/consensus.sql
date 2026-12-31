-- key: month, measure
-- Bloomberg's consensus as MNI's tables print it, rounded to a tenth. Kept by hand in data/consensus.csv.
select month, measure, consensus::double as consensus
from read_csv('data/consensus.csv', all_varchar = true)
