-- What This Year in Slop can say: each fact with last year's number, the change, and what to say along with it.
with years as (
  select year(month) as y, sum(new_repos) / sum(days) as repos, sum(new_accounts) / sum(days) as accounts
  from by_month group by all
),
decembers as (select year(day) as y, * from commit_search.days where month(day) = 12 and not incomplete),
latest as (select max(year) as y from commit_search.builders),
facts as (
  select 1 as place, 'Public commits on one Tuesday in December' as fact, y, commits::double as n, 'one day, not an average' as say_with_it from decembers
  union all
  select 2, 'Commits matching the Claude co-author search', y, signed_by_claude, 'GitHub''s count is rough, and only for agents that sign' from decembers
  union all
  select 3, 'New public repositories a day', y, repos, 'deleted ones are missing from older years' from years
  union all
  select 4, 'New GitHub accounts a day', y, accounts, 'accounts, not developers: some are bots or second accounts' from years
  union all
  select 5, '% of projects with 100 commits in their first month', year, over_100_commits_pct, 'a sample of about 100 projects a year with 50 stars or more' from pace
  union all
  select 6, '% of projects released within 30 days', year, released_pct, 'the same sample' from pace
  union all
  select 7, '% of people with a commit signed by Claude who joined GitHub that year', year, round(100.0 * account_from_this_year / nullif(people, 0), 1), 'up to 100 hits per sampled moment on one day' from commit_search.builders where commits = 'signed by Claude'
  union all
  select 8, '% with no earlier public Claude match', year, round(100.0 * first_signed_this_year / asked, 1), 'up to 40 accounts with complete searches' from commit_search.builders where asked > 0
  union all
  select 9, 'New Rust rewrites', year, rewrites, 'by what the description says' from rewrites.by_year where language = 'Rust'
  union all
  select 10, 'Commits that say "' || saying || '", 1-14 December', year, commits, 'matches words, not meaning' from commit_search.sayings where not incomplete
)
select
  now.fact,
  round(now.n, 1) as this_year,
  round(before.n, 1) as last_year,
  round(now.n / nullif(before.n, 0), 1) as change,
  now.say_with_it
from facts now
join latest on now.y = latest.y
left join facts before on before.fact = now.fact and before.y = now.y - 1
order by now.place, now.fact
