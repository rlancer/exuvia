-- Projects of the catalogue that say they are a rewrite of something in another language, and how much of it agents signed.
-- key: repo
select repo, url, regexp_extract(description, '(?i)\brewr(?:ite|itten|iting)\b.*?\bin (?:pure |safe |idiomatic |modern )?(rust|golang|go|zig|typescript|python|c\+\+|swift|kotlin|java|c#)(?:\W|$)', 1).lower() as into_language,
  label, stars, marked_share, commits, agents, created_at, description
from catalogue
where suspected is null and into_language <> ''
  and not regexp_matches(description, '(?i)\brewrite (your|any|it in)\b')
order by stars desc
