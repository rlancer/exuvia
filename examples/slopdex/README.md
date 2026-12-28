# Slopdex

Slopdex measures public agent credits in recent GitHub commits and describes
how active repositories were in their first month. *The Sloppies* are its
yearly awards and report. The name is a joke. Nobody’s work is scored.

The [catalogue](https://github.com/rlancer/exuvia/releases/tag/slopdex-data)
covers public non-fork repositories created since January 2025 with at least
50 stars at observation. A repository can be deleted, unavailable, omitted by
search or opted out. The pilot is a separate stratified time-window sample.

## The catalogue

```sql
select repo, stars, agents, description
from 'https://github.com/rlancer/exuvia/releases/download/slopdex-data/slopdex.parquet'
where label = 'AI-built' order by stars desc
```

| Node | What it does |
|---|---|
| `catalogue` | One row per project: its label, stars, agents, pace and releases. From the files of `tools/collect.py` when they are there, else from the release. |
| `platform_coverage` | Overlapping platform counts, split by evidence source. |
| `catalogue_summary` | How many projects have each label, by year. |
| `rewrites_found` | The ones that say they are a rewrite in another language. |
| `star_history` | Stars a day of the AI-built and AI-heavy projects with 1,000 stars or more. |
| `awards` | Up to ten candidates for each award. Review imports, automation and suspicious star patterns before naming winners. |

[The workflow](../../.github/workflows/slopdex-catalogue.yml) collects it and
publishes the release, when somebody starts it. Start fresh for a new snapshot. Turn off `fresh` only to resume an interrupted collection with the same collector code. To do it
yourself, with `GITHUB_TOKEN` set:

```bash
cd examples/slopdex
uvx --from exuvia python tools/collect.py    # stops and carries on by month
uvx --from exuvia python tools/stars.py
uvx --from exuvia python tools/suspects.py
uvx exuvia run . catalogue_summary platform_coverage awards
uvx --from exuvia python tools/release_notes.py
```

Use an empty `catalogue/` directory for a fresh local run. Resuming preserves
the search cutoff and completed months. The release manifest records month
counts, skips, revision and checksums. Star curves have a separate observation
time. The static site reads the published release. After refreshing the data,
run the site deploy to pick it up.

### Reading the labels and platform table

We take up to 100 recent default-branch commits **before** removing merges
and recognized routine bots. `commits_read` is the remaining denominator.
With at least ten eligible commits and no pre-2025 history, AI-built means
at least 80% marked, AI-heavy means 50% to under 80%, Some AI means a
positive share below 50%, and No marks means zero. These are shorthand for
recent credits. They cannot tell who originally built the project, whether
uncredited work used AI, or what fraction of the code was generated.

- `lib/marks.py` checks author accounts, co-author and assistance trailers
  (including parenthetical notes and `<model> via <tool>` forms), and
  dedicated credit lines. Model-only trailers (such as `Assisted-by:
  claude-opus-5.6` or `Co-authored-by: GPT-5`) count toward `commits_marked`
  and are stored in `model_credits`, without guessing a platform in `agents`.
  `agent_counts` follows the order of `agents`. A multi-agent commit counts
  once per credited platform but only once in `commits_marked`.
- `early_marked` and `early_read` use the newest 100 commits **within**
  the first 30 days. Require a complete observation window and at least
  ten eligible early commits before comparing shares. The raw activity
  count includes merges and automation and can include imported work.
- `pr_agents` uses recognized bot authors and task/session links from up to
  20 recently updated merged pull requests per repository. A link can refer
  to a review. `branch_agents` records weaker prefix matches. PRs cover
  a different time range and can target other branches. None changes the
  commit label. PR text, branch names, task IDs and URLs are discarded.
- `agent_files` records setup paths. Shared AGENTS.md has no platform of its
  own. Files can come from templates and do not establish usage.
- `platforms.csv` counts repositories per platform across the whole catalogue.
  `high_mark` means the project qualifies across all agents together.
  `pr_without_mark` and `config_without_mark` count matching evidence without
  that platform’s recent commit credit. Columns overlap. Null means a check
  was unavailable or unsupported. Older releases lack PR and early evidence
  and may attribute model names to platforms. Refresh before comparing rules.

Signing defaults, squash merges and edits under human identities affect
platforms differently. Never interpret this table as market share. To check
coverage, independently sample linked pull requests and app-authored changes
per platform, including unmarked controls. Review the underlying commits
and record ambiguous cases. A link alone cannot establish code authorship.

### Page screening

Only projects with at most two forks are screened. A page referencing a
reported domain can be listed without links. Related-domain or script and
shared-filename matches alone are withheld by name. A shared filename
does not establish shared contents. `activity_label` preserves the original
commit classification where available. Screening flags are suspicions,
and their share of the catalogue cannot estimate malware prevalence.

**To have a project left out**, open an issue that names it. It goes in
`data/opt_out.txt`, and from the next release.

## The web app

It is live at [exuvia.run/demos/slopdex](https://exuvia.run/demos/slopdex/).
`views/this_year_in_slop` is *The Sloppies*, the yearly awards and report, the
catalogue itself, to search and sort, and the list of suspected malware, whose
names are text and never links.

The winners in the report are picked by hand and kept in
`views/this_year_in_slop/awards.json`. They are favourites, not the top of the
`awards` node, and one that leaves the catalogue leaves the page. They are
for independent makers, not for a company’s own projects. Say “Sloppy winner”,
never “sloppy project”.

| Node | What it is for |
|---|---|
| `arrivals` | AI-built and AI-heavy projects by month. |
| `first_month` | How fast new projects moved, 2025 against 2026. |
| `star_race`, `fast_starts` | The most stars week by week, and who reached 1,000 retained stars by calendar day 7 (creation is day 0). |
| `recompiled` | Projects that say they recompile or decompile something. |
| `language_shift` | Which languages, 2025 against 2026. |
| `fakes`, `suspect_list` | Screening flags among collected repositories, and reported-domain matches. |
| `specimens` | A card for each AI-built and AI-heavy project. |
| `star_curves` | The stars, week by week, of those with 1,000 or more. |

```bash
cd examples/slopdex
uvx exuvia run . star_race fast_starts arrivals first_month recompiled language_shift fakes suspect_list specimens star_curves platform_coverage
uvx exuvia serve .
```

Every project has a page (`#project=owner/name`), and every owner a *Year in
Slop* (`#year=owner`) with a picture to save. A link to one of them shows the
report's picture where it is shared. `tools/pages.py` gives the projects with
1,000 stars or more, and the winners, a page with a picture of their own, and makes the README
badges. It runs after `exuvia publish-view`, on the folder that made:

```bash
uv run --with pillow python examples/slopdex/tools/pages.py examples/slopdex dist https://example.com/slopdex/
```

`uv run --with fonttools --with brotli python tools/fonts.py` makes its
typefaces, Bowlby One and Hanken Grotesk (SIL Open Font License 1.1).

## Run the pilot

It needs a GitHub token, which can be one with no permissions at all, since
everything it reads is public:

```bash
uvx exuvia env set GITHUB_TOKEN examples/slopdex    # asks for the token
uvx exuvia run examples/slopdex pilot_results hand_check highlights
uvx exuvia serve examples/slopdex
```

`--param sample_size=1000` reads more, and `--param seed=1` draws another
sample. [The workflow](../../.github/workflows/slopdex-pilot.yml) runs it on
GitHub Actions with the token every job has, so it costs nothing, and puts the
results in the run's summary.

| Node | What it does |
|---|---|
| `pool` | A random sample of repositories with 10 stars or more, by creation year and star band, and how many of each GitHub has. |
| `history` | What each one is, and its newest 100 commits: marked, unmarked or excluded. |
| `projects` | Every sampled project with its label, its pace, and how often agents and unmarked commits took turns. |
| `pilot_results` | How many qualify in each stratum, and about how many that makes on all of GitHub. |
| `agents_seen` | Which agents left marks, and where. |
| `hand_check` | Forty projects to check by hand. |
| `by_month` | New public repositories and new accounts, by month since 2023. |
| `commit_search` | One Tuesday a month: indexed commits and Claude co-author text matches. What commits say. Who is new. |
| `pace` | What projects did in their first 30 days, by the year they were created. |
| `rewrites`, `rewrites_by_year` | Projects that say they are a rewrite in Rust, Go, Zig and others, and which have marks. |
| `highlights` | The facts for the video, each with last year's number and what to say along with it. |

`commit_search` takes about five minutes, because GitHub allows 30 of its
searches a minute.

## Interpreting the pilot

Use the catalogue counts for the 50-star bands. The pilot draws from ten
random time windows per stratum. `window_id` is local to year and band.
The Wilson bounds are independent-binomial diagnostics. Clustering,
changing stars and missing rows can add uncertainty. Repeat the draw across
seeds before extrapolating and weight strata by their populations.

The pilot’s historical pace samples and the report’s matched-month catalogue
use different populations. Prefer `first_month` for the report. It compares
the same complete months in 2025 and 2026, excluding pre-2025 histories
and flagged pages. More recent repositories have had less time to reach
50 stars. Neither early commit counts nor publication timestamps establish
a productivity effect. Release times use the first release by creation order.
The fastest-release candidates use elapsed seconds, including sub-minute
releases. Check imports and automated publication manually.

Public commit search uses one Tuesday per month and matches text. Incomplete
day counts are retried in smaller windows and unresolved comparisons are
omitted. The account sample favors active users. A missing prior public
match cannot establish first use. The rewrite check filters top-star search
results and does not estimate attribution across all rewrites.
