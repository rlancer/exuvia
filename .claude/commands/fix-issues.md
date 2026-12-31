---
description: Run a round of fixes over the open issues on rlancer/exuvia, with one worker per area, and end with fewer open issues than it began with
argument-hint: "[issue numbers or a label; nothing means every open issue that is not parked]"
---

# A round of issue fixes

You orchestrate a round of fixes over the open issues on `rlancer/exuvia`.
Workers do the fixing; you decide, review, merge, ship and close. Read
`AGENTS.md` first (and `ui/AGENTS.md` before any UI work): it says how a
change ships. This file says how a round runs, and where it differs from
`AGENTS.md` for the length of the round, this file wins.

Scope: $ARGUMENTS (nothing given: every open issue without the `parked`
label).

**The round's goal is fewer open issues at its end than at its start.**
Count them before you begin and when you finish, and report both numbers.
A round that closes ten and files ten has not done its job.

## 1. Read, then ask once

- Start from current `main`: `git fetch origin main` and branch the round
  from `origin/main`. Workers' worktrees branch from your HEAD, so do this
  before you spawn any.
- List the issues afresh and read each with its comments:
  `gh api "repos/rlancer/exuvia/issues?state=open&per_page=100"`. Leave
  `parked` ones alone. The owner's comments are decisions: don't reopen
  them.
- Sort each issue into: **fix** (the issue and the code say what to do),
  **decide** (it says "to decide", has more than one reasonable behaviour,
  touches sign-in or security, changes what a person sees by default, or
  needs a key or access you don't have), **feature** (build only with a
  clear design), **leave** (the owner's comment parks it).
- **Spawn the workers for the "fix" issues first (section 2), then ask the
  owner about every "decide" issue in one go**, with the question dialog:
  one question an issue, the options with what each means, your
  recommendation first. The dialog blocks you until it is answered, so
  workers spawned before it run while it is open. Don't guess a product decision, and don't save the
  questions for the final report: a round that ends with "needs your
  decision" on five issues leaves five issues open.
- If a fix can only be checked against a real service (a model API, a
  mail server), say so in the same dialog and ask for the access. A key
  for the Claude API goes in an environment variable the owner adds
  themselves under a name that is not `ANTHROPIC_API_KEY` (the session
  runtime withholds that one), and only a new session sees it: plan a
  worker session for that part: a new cloud session, not a subagent, since
  a subagent shares this session's environment. Set a spend cap in the brief and have the
  worker report its spend.

## 2. Workers

- Group the issues by the files they touch, one worker a group, so no two
  workers edit the same file. Three workers at most at once: the session
  has four cores and a fixed disk allowance, and each worktree sets up its
  own environment.
- **Spawn them in one message**, one `Agent` call each, with
  `subagent_type: "general-purpose"`, `model: "opus"`,
  `isolation: "worktree"` and `run_in_background: true`. Then wait for
  their notifications; don't poll them, and don't do a worker's issues
  yourself while it runs.
- A worker sees only its brief. Write one self-contained brief a worker:
  its issues pasted in full with the comments that matter, the files it
  owns, the files it must not touch, the commands below,
  "commit on your worktree branch; no push, no PR, no issue comments", and
  the hand-back (with its branch name and last commit): per issue fixed / partly (what remains) / not fixed
  (why), the commands run with their counts, what was not tested, and
  what it noticed and did not fix.
- Every fix has a test that fails without it. Never skip, disable or
  loosen a test. A test that fails once is a bug to root-cause.
- Anything a person would see is checked in the real app in Chromium at
  the widths the issue names, with numbers before and after.
- **A fix is not done while it leaves a corner the worker knows about.**
  A worker that writes "not handled: …" for a case its own change created
  handles it, or hands back "partly" so the issue stays open with that
  note. It does not become a new issue.
- **Anything that calls an outside API is tried against it** before it
  ships, at least once, on the model or service a user gets by default.
  Unit tests against an SDK's types do not show what the service accepts.

### Commands

Workers run the tests for what they changed (`pytest -q tests/<file>`,
the UI checks for `ui/`), not the full suite: several full suites at
`-n 4` at once overload the session. You run the full suite on the merged
tree (section 4).

- Set up: `python scripts/dev.py sync`, `python scripts/dev.py ui-build`
- Python: `EXUVIA_TEST_CHROME=/usr/bin/google-chrome uv run --with pytest-xdist==3.8.0 --with pytest-timeout==2.4.0 pytest -n 4 -q -p no:cacheprovider --timeout 300 --timeout-method thread -o faulthandler_timeout=280`
  (about 1,200 tests, two to three minutes); `uvx ruff@0.14.0 check exuvia tests scripts`
- UI: `cd ui && bun run typecheck && bun run test && bun run build`
- Site and docs: `cd site && bun run build`;
  `uv run pytest -q tests/test_docs.py tests/test_doc_links.py`
- GitHub: only `gh api` (REST) where `gh pr` is refused. Open a PR with
  `gh api repos/rlancer/exuvia/pulls -f title=... -f head=<branch> -f base=main -F body=@file`.

## 3. What workers notice: fix it, don't file it

This is where a round differs from `AGENTS.md`'s "when in doubt, file it".
In a round, each thing a worker noticed and did not fix goes one of three
ways, and you choose:

1. **Fix it in the round** when it is small and clear: a wrong comment or
   docstring, a wording, a swapped argument in a test, a stale link, a
   missing word in the README, a one-line guard, an untested corner that
   one request or one test would settle. Do it yourself or send it back
   to the worker that owns the file (`SendMessage` to that worker keeps
   its context; a new `Agent` call starts from nothing). It ships in the round's PR and needs
   no issue.
2. **File it** only when it is real and not small: it has a repro or
   output you saw (not "may", "not tried", "worth checking"), a person
   or a release is affected, and fixing it is more than the round can
   carry. Search first; one issue a problem.
3. **Drop it into the PR's "Not tested" or "Behaviour to know about"**
   when it is a limit of the fix rather than a defect, or a hunch nobody
   reproduced. A hunch becomes an issue once someone has seen it happen.

Anything security-sensitive goes to the owner in your message, never
into a public issue.

Before the last PR of the round, **sweep**: list the issues this round
filed, and fix every one that fits the first kind after all. The round
should file a handful at most; if it is about to file more than a third
of what it closes, stop and fix more of them instead.

## 4. Review, merge, ship

- Review every diff yourself before merging it into your branch; a
  worker's claim is not verification. Read a change to sign-in line by
  line.
- Few PRs: every merge that touches the package is a release that cannot
  be undone. One PR for workflows and docs (no release), one for code,
  a later one only for work that had to wait (a decision, a key).
- On the merged tree: ruff, the UI checks if `ui/` changed, the site build
  if docs changed, and the full Python suite **twice**. Then open the PR
  as `AGENTS.md` says, with auto-merge.
- After each merge: check CI on `main`, then Release, Publish and Image
  on the tag, and that PyPI and GHCR have the same version.
- Push only to the branch the session was given; after a merge, bring it
  up to date with `git merge origin/main`, never a reset or a force-push.

## 5. Close

- A squash merge closes only some of the issues its message names. List
  what is still open and close each fixed one by hand, with a comment
  naming the PR and the version. A partly fixed issue stays open with a
  comment saying what remains.
- Report: the open count before and after; each PR with its release and
  whether PyPI and GHCR have it; per issue fixed / partly / left and why;
  what was tested and what was not; what the round filed, with links, and
  why each could not be fixed in the round; what the owner still has to
  decide or do.
