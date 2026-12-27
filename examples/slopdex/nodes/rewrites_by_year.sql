-- New projects each year that describe themselves as a rewrite in each language.
pivot rewrites.by_year on year using sum(rewrites) group by language order by language
