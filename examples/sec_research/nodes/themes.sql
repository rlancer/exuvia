-- The themes to look for and what counts as each, kept by people in data/themes.csv.
-- key: theme
select theme, what_counts from read_csv('data/themes.csv')
