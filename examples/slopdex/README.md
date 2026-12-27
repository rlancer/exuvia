# Slopdex (pilot)

Which of the projects made since 2025 were built with AI agents, and how fast
did they move? The Slopdex will be a catalogue of them, and *This Year in
Slop* its yearly report. The name is a joke about the word: nothing here
scores anybody's project.

This is the pilot. It reads about 500 random public repositories and answers
two questions before anything bigger is built: how many qualify, and whether
the labels hold up when a person checks them.

## Run it

It needs a GitHub token, which can be one with no permissions at all, since
everything it reads is public:

```bash
uvx exuvia env set GITHUB_TOKEN examples/slopdex    # asks for the token
uvx exuvia run examples/slopdex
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
