# AGENTS

Instructions for coding agents working in this repo. `README.md` is the
overview, `docs/` holds the reference pages, and `CONTRIBUTING.md` covers
dev setup, testing, the site and releasing.
`ui/AGENTS.md` says how the UI is built (Astryx components and StyleX, and
nothing else) and what its hierarchy is: read it before changing `ui/`.
`video/AGENTS.md` says what to check before making a video, that every one is
4K, and how they are published to YouTube: read it before making or uploading
one.

## Every change ships as a PR against `main`

- Start a feature branch from current `origin/main`, commit there, push it
  and open a pull request with `gh pr create --base main`. Never push
  directly to `main`.
- **Don't ask first.** Committing, pushing and opening the PR are part of
  finishing the task, not a separate decision: when a change is ready, open
  the PR (or push to the task's open PR) without stopping to ask "commit?",
  "push?" or "open a PR?". A task is not done while its changes sit
  uncommitted or on a branch with no PR.
- **Turn on auto-merge.** Right after `gh pr create --base main`, run
  `gh pr merge <number> --auto --squash` so the PR squash-merges by itself
  once CI is green. Don't ask first, and don't merge by hand before the
  checks pass. A merge to `main` deploys the website
  (`.github/workflows/deploy-site.yml`). A merge to `main` that changes the
  package (`exuvia/`, `ui/`, `pyproject.toml`, `uv.lock`, the Dockerfile) is
  a release: once CI has passed on that commit on `main`, `release.yml`
  tags the next patch version and publishes to PyPI (`publish.yml`) and
  GHCR (`image.yml`), and neither can be undone. So put changes that belong
  together in one PR rather than one release each. The version comes from
  that tag; never write one into a file. A
  `release:minor`, `release:major` or `release:skip` label on the PR
  changes the bump; add one only when asked to. If GitHub says "Auto merge
  is not allowed for this repository", leave the PR open and say so.
- **Fix red CI.** After opening the PR, watch its checks
  (`gh pr checks <number> --watch`). If one fails, read the log, fix it on
  the same branch and push; auto-merge picks the PR up once it is green.
  Fix what the failure points at, nothing more. Stop after 3 failed
  attempts and report which check fails and why.
- **Where `gh pr` is refused** (a cloud session allows only `gh api`):
  open the PR with
  `gh api repos/rlancer/exuvia/pulls -f title=... -f head=<branch> -f base=main -F body=@<file>`,
  turn on auto-merge with
  `gh api -X PUT repos/rlancer/exuvia/pulls/<n>/ccr/auto_merge -f merge_method=squash`,
  and subscribe to the PR's activity instead of watching its checks.
- **Test before the PR.** `python scripts/dev.py sync` and
  `python scripts/dev.py ui-build` set up. For an isolated example-view
  edit (only files under `examples/<example>/views/<view>/...` for an
  example mapped in `scripts/ci_scope.py`) or a docs/site-only edit, run
  the same focused check CI runs instead of the full suite:
  `uv run python scripts/ci_scope.py check` (which compiles the changed
  view(s), runs the example's targeted pytest files — including headless
  Chrome view-render checks when Chrome and `exuvia/static` are present —
  or the docs tests, and exits non-zero if the diff requires the full
  suite); for docs/site edits, also run `cd site && bun run build`. For
  shared code, mixed changes, or unmapped examples, run
  `uvx ruff@0.14.0 check exuvia tests scripts` and
  `uv run --with pytest-xdist==3.8.0 --with pytest-timeout==2.4.0 pytest -n 4 -q -p no:cacheprovider --timeout 300 --timeout-method thread -o faulthandler_timeout=280`
  (with `EXUVIA_TEST_CHROME=/usr/bin/google-chrome` where there is a
  Chrome, or the browser tests are skipped; a test that hangs is named,
  with its stack, after 300 s, as in CI); for `ui/`,
  `bun run typecheck && bun run test && bun run build` there; for docs,
  `cd site && bun run build`. A test that fails once is a bug to find, in
  the test or the code: never skip or disable one, and never rerun past
  it. Code that calls an outside API (a model, a mail server) is tried
  against the real one before it ships, on the model or service a user
  gets by default.
- **After a release merges, check it**: CI on `main`, then Release, Publish
  and Image on the new tag
  (`gh api "repos/rlancer/exuvia/actions/runs?per_page=15"`), and that PyPI
  and `ghcr.io/rlancer/exuvia` have the same version. A version on one and
  not the other is finished by re-running the failed job on its tag
  (`CONTRIBUTING.md`, "Releasing").
- **Close what you fixed.** A squash merge closes only some of the issues
  its message names: list what is still open and close each fixed one by
  hand, with a comment naming the PR and the version. A partly fixed issue
  stays open with a comment saying what remains.
- **After your PR merges**, carry on from `main` with
  `git fetch origin main && git merge origin/main`: no reset and no
  force-push on a branch that has been pushed.
- Report the PR link when you finish, with whether auto-merge is on, whether
  CI is green, the version it released and whether PyPI and GHCR both have
  it, what you tested and what you did not.

## Fix what is small, file the rest

Every session that touches exuvia, whether it is changing exuvia or only
using it (building a project on it, running its CLI, its MCP tools or its
workbench, deploying it), deals with what it runs into: it fixes what is
small, and files the rest as an issue on `rlancer/exuvia`. A problem that only
reaches the session's final report is lost when the session ends.

- **What counts.** Anything wrong with exuvia that is not the task at hand:
  a bug, a crash, a command or tool that fails on valid input, a flaky or
  slow test, a CI or release workflow misbehaving, a doc, error message or
  instruction (this file included) that is wrong, unclear or out of date, a
  rough edge in the UI, a missing feature you needed and worked around.
- **Fix it in this session, without asking first, when it is small**: the
  cause is clear, the fix is a few lines, and a test or a check shows that it
  works. A fix you ship needs no issue. If there is one already, name it in the
  PR ("Fixes #123").
- **In a PR of its own**, not in your task's, unless it is in lines your task
  changes anyway. A merge that changes the package is a release: put a
  session's small fixes to the package in one PR, not one each. Your task
  comes first: make the fix when it blocks you, or once the task's PR is open.
- **File an issue, also without asking, for what you can't fix here**, and say
  in it why: it is large, its cause is not clear, it needs the owner's
  decision (a product behaviour, a default, anything in the sign-in), or your
  session can't push to this repo. When in doubt whether it is small, file it.
- **Search before you do either**, issues and open PRs at once:
  `gh api -X GET search/issues -f q='repo:rlancer/exuvia is:open <terms>'`.
  If a PR is already fixing it, leave it to that one. If there is an issue
  you won't fix, add a comment with what you saw instead of a duplicate.
- **Open it** with
  `gh api repos/rlancer/exuvia/issues -f title='<the problem>' -f body='<details>'`
  (add `-f 'labels[]=bug'`, `enhancement` or `documentation` where one
  fits). If `rlancer/exuvia` is not in your session, attach it first. One
  issue per problem; the title names the problem, not the fix.
- **The body** says what you were doing, the exact command and error or
  output, what you expected, the exuvia version or commit, and how to
  reproduce it. Leave out secrets, tokens, credentials and anyone's private
  data.
- **Nothing security-sensitive in an issue.** The repo is public: a way
  around the sign-in, a credential that reaches code it should not, a
  hole in the sandbox goes to the owner in your final message, not into an
  issue, a PR description or a commit message.
- **Report** the fixes you made and the issues you opened or commented on,
  with their links, when you finish.
- **In a round of issue fixes** (`/fix-issues`,
  `.claude/commands/fix-issues.md`) the rule is stricter: only what was
  seen to happen and is too large for the round becomes an issue. The round ends with fewer open
  issues than it began with.

## What the owner has decided

Don't reopen these, and don't file issues against them.

- "We don't need to protect against things an admin would configure": no
  guards against a hub's own admin or its configuration.
- On a hub with the local executor, node code runs as the hub's OS user.
  That is documented (`docs/execution-model.md`), not to be isolated.
- A fresh process for each node run is the design (`exuvia/pool.py`): no
  reuse of workers and no fork server (#404, parked).
- Issues labelled `parked` are left alone until the owner takes the label
  off.
- A question of product behaviour (what a person sees by default, who is
  notified, anything in the sign-in) is the owner's: ask, with the options
  and your recommendation, rather than guess or leave it for the final
  report.

## Publishing videos to YouTube

`video/AGENTS.md` says how a finished video goes to the channel @exuvia_run
(which files, which channel, how the upload is done through the YouTube API
with Chrome as fallback, Unlisted unless asked): read it before uploading
one, wherever the files are.
