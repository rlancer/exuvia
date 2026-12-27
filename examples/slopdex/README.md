# Slopdex

Which of the projects made since 2025 were built with AI agents, and how fast
did they move? The Slopdex is a catalogue of them, and *This Year in Slop*
its yearly report. The name is a joke about the word: nothing here
scores anybody's project.

There are two parts. **The catalogue** has every public repository created
since 2025 with 50 stars or more, and is published as the
[`slopdex-data`](https://github.com/rlancer/exuvia/releases/tag/slopdex-data)
release. **The pilot** came first. It reads about 500 random public repositories and answers
two questions before anything bigger is built: how many qualify, and whether
the labels hold up when a person checks them. It also collects what the
report can say about the year on GitHub as a whole.

## The catalogue

```sql
select repo, stars, agents, description
from 'https://github.com/rlancer/exuvia/releases/download/slopdex-data/slopdex.parquet'
where label = 'AI-built' order by stars desc
```

| Node | What it does |
|---|---|
| `catalogue` | One row per project: its label, stars, agents, pace and releases. From the files of `tools/collect.py` when they are there, else from the release. |
| `catalogue_summary` | How many projects have each label, by year. |
| `rewrites_found` | The ones that say they are a rewrite in another language. |
| `star_history` | Stars a day of the AI-built and AI-heavy projects with 1,000 stars or more. |
| `awards` | Ten candidates for each award. Not winners: stars can be bought and labels can be wrong, so a person looks first. |

[The workflow](../../.github/workflows/slopdex-catalogue.yml) collects it and
publishes the release, when somebody starts it. That takes about four hours,
most of them waiting for GitHub's hourly limit, and costs nothing. To do it
yourself, with `GITHUB_TOKEN` set:

```bash
cd examples/slopdex
uvx --from exuvia python tools/collect.py    # stops and carries on by month
uvx --from exuvia python tools/stars.py
uvx --from exuvia python tools/suspects.py
uvx exuvia run . catalogue_summary awards
```

**Suspected malware** is a label of its own, for bait that poses as a popular
app. `lib/suspects.py` gives it for what a project's install page does: it
hides an address that researchers reported for malware, or it is scrambled and
20 or more accounts have a project with the same files. Many stars and no
forks are not enough, because honest small tools and research code look like
that too. Nothing of it is run, so the label is a suspicion and not proof. The
project is named, with the reason in `suspected`, and not linked to.

**To have a project left out**, open an issue that names it. It goes in
`data/opt_out.txt`, and from the next release.

## The web app

It is live at [exuvia.run/demos/slopdex](https://exuvia.run/demos/slopdex/).
`views/this_year_in_slop` is the yearly report, *This Year in Slop*, the
catalogue itself, to search and sort, and the list of suspected malware, whose
names are text and never links.

| Node | What it is for |
|---|---|
| `arrivals` | AI-built and AI-heavy projects by month. |
| `first_month` | How fast new projects moved, 2025 against 2026. |
| `star_race`, `fast_starts` | The most stars week by week, and who had 1,000 within a week. |
| `recompiled` | Projects that say they recompile or decompile something, nearly all of them games. |
| `language_shift` | Which languages, 2025 against 2026. |
| `fakes`, `suspect_list` | How much of the newest month is suspected malware, and which projects. |
| `specimens` | A card for each AI-built and AI-heavy project. |
| `star_curves` | The stars, week by week, of those with 1,000 or more. |

```bash
cd examples/slopdex
uvx exuvia run . star_race fast_starts arrivals first_month recompiled language_shift fakes suspect_list specimens star_curves
uvx exuvia serve .
```

Every project has a page (`#project=owner/name`), and every owner a *Year in
Slop* (`#year=owner`) with a picture to save. A link to one of them shows the
report's picture where it is shared. `tools/pages.py` gives the projects with
1,000 stars or more a page with a picture of their own, and makes the README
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
| `history` | What each one is, and its newest 100 commits: made by an agent, or by nobody who said so. |
| `projects` | Every sampled project with its label, its pace, and how often agents and unmarked commits took turns. |
| `pilot_results` | How many qualify in each stratum, and about how many that makes on all of GitHub. |
| `agents_seen` | Which agents left marks, and where. |
| `hand_check` | Forty projects to check by hand. |
| `by_month` | New public repositories and new accounts, by month since 2023. |
| `commit_search` | One Tuesday a month: all public commits, and those Claude signed. What commits say. Who is new. |
| `pace` | What projects did in their first 30 days, by the year they were created. |
| `rewrites`, `rewrites_by_year` | Projects that say they are a rewrite in Rust, Go, Zig and others, and whether agents did it. |
| `highlights` | The facts for the video, each with last year's number and what to say along with it. |

`commit_search` takes about five minutes, because GitHub allows 30 of its
searches a minute.

## What the pilot found

The run of 27 December 2026 read 498 repositories:

| Created | Stars | On GitHub | AI-built | AI-heavy |
|---|---|---|---|---|
| 2025 | 10-49 | 165,147 | 1 of 83 | 0 of 83 |
| 2025 | 50-499 | 44,309 | 1 of 83 | 1 of 83 |
| 2025 | 500+ | 6,400 | 0 of 83 | 2 of 83 |
| 2026 | 10-49 | 225,596 | 8 of 83 | 3 of 83 |
| 2026 | 50-499 | 73,686 | 4 of 83 | 4 of 83 |
| 2026 | 500+ | 10,437 | 8 of 83 | 10 of 83 |

- **About 5,000 projects with 50 stars or more would be AI-built**, and about
  10,000 with the AI-heavy ones. The samples are small, so either could be off
  by half or more.
- **The marks hold up.** Everything a mark was signed with is an agent's
  account, address or name.
- **The labels miss some.** 41 of the 236 projects with no marks have a file
  that sets an agent up.
- **It is cheap.** The run took 116 of the 5,000 points an hour GitHub gives.
  History comes ten projects to a point, so all 135,000 with 50 stars or more
  would take about three hours.

The same seed draws nearly the same sample, not exactly: stars change, and
the current year gets longer.

## The year, for the video

From the same day, `highlights` and the tables behind it:

| | 2025 | 2026 |
|---|---|---|
| Public commits on the second Tuesday of December | 5.1 million | 14.5 million |
| Of those, signed by Claude (GitHub's count is rough) | 0.9% | 14% |
| New public repositories a day | 158,000 | 267,000 |
| New accounts a day | 109,000 | 202,000 |
| Projects with 100 commits in their first month (sample) | 3% | 27% |
| Projects with a release within 30 days (sample) | 24% | 49% |
| New projects that say they are a rewrite in Rust | 134 | 465 |
| Commits that say "slop", 1-14 December | 2,277 | 24,095 |

- **39 of 40 people drawn from those Claude co-signed with in December had no
  such commit before 2026.** One in five of them joined GitHub this year.
- **15 of the 29 Rust rewrites with 10 commits or more have an agent's mark**,
  among them Skyrim, Deux Ex and Warcraft III.

An account is not a developer, a signed commit is not all of AI, and the
samples are of about 100 projects a year. Say so where it matters.

## The labels

| Label | Commits marked by an agent |
|---|---|
| **AI-built** | 80% or more |
| **AI-heavy** | 50% to 79% |
| **Some AI** | fewer |
| **No marks** | none |

A project needs 10 commits to get one, and none from before 2025: an old
project that moved to a new repository is an **Older project**. Merges and routine bots such as
Dependabot don't count. `lib/marks.py` has what counts as a mark: an agent's
own account as the author, a trailer that names it, or a line it adds to the
message.

## What the numbers can't say

- **A mark says an agent took part**, not that no person did.
- **No mark says nothing.** Some agents never sign, and signing can be turned
  off. `no_marks_but_agent_files` counts the projects that have a file such as
  `CLAUDE.md` but no marked commit.
- **They are about projects people noticed.** Most public repositories have
  fewer than 10 stars, and the sample has none of those.
- **The newest 100 commits** are read, so a long project is judged on its
  recent work.
- **Agents can't be ranked by them.** One that signs every commit by default
  shows up far more than one that doesn't.

No name or address of a person is kept, only how many different ones a
project's commits have.
