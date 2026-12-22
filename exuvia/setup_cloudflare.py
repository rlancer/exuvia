"""``exuvia setup cloudflare``: the files that deploy a project's view for free.

GitHub Actions runs the pipeline and builds the view on a cron; Cloudflare
Workers serves the static files. The README's "Deploy free" section shows the
same two files (tests/test_setup_cloudflare.py holds them together).

With ``--publish`` it also does the rest from this machine, through ``git``
and the GitHub CLI: the repository, the two secrets, the commit and the push.
Each step is skipped when it is already done, so a run that stopped half way
is finished by running it again.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from croniter import croniter

from .project import NODE_NAME, Project

DEFAULT_CRON = "17 8 * * 1"
GUIDE = "https://exuvia.run/docs/deploy-free/"
SECRETS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID")
IGNORED = (".exuvia/", ".env", "dist/", ".wrangler/")
# A Worker with a workers.dev address: one DNS label.
WORKER_NAME = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
CRON_FIELD = re.compile(r"[0-9A-Za-z*/,-]+")

WRANGLER = """\
{
  "name": "@NAME@",
  "compatibility_date": "2026-11-01",
  "assets": {
    "directory": "./dist",
    "html_handling": "auto-trailing-slash"
  }
  // Optional: attach a custom domain on a Cloudflare zone:
  // "routes": [{ "pattern": "climate.example.com", "custom_domain": true }]
}
"""

WORKFLOW = """\
name: @TITLE@

on:
  push:
    branches: [@BRANCH@]
  schedule:
    @CRON_NOTE@
    - cron: "@CRON@"
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: @GROUP@

jobs:
  publish:
    runs-on: ubuntu-latest
    timeout-minutes: 30
@DEFAULTS@    steps:
      - uses: actions/checkout@v5
      - uses: astral-sh/setup-uv@v7
        with:
          enable-cache: true
          cache-dependency-glob: |
            **/pyproject.toml
            **/wrangler.jsonc

      - name: Run the pipeline and build the app
        run: |
          uvx exuvia run .
          uvx exuvia publish-view . @VIEW@ --out dist --no-precompress
          cat <<'EOF' > dist/_headers
          /assets/*
            Cache-Control: public, max-age=31536000, immutable

          /data/*
            Cache-Control: public, max-age=31536000, immutable
          EOF

      - name: Deploy to Cloudflare
        env:
          CLOUDFLARE_API_TOKEN: ${{ secrets.CLOUDFLARE_API_TOKEN }}
          CLOUDFLARE_ACCOUNT_ID: ${{ secrets.CLOUDFLARE_ACCOUNT_ID }}
        run: npx --yes wrangler@4 deploy
"""


def add_parser(setup: Any) -> None:
    p = setup.add_parser(
        "cloudflare",
        help="deploy a view for free: writes the GitHub Actions workflow and wrangler.jsonc for Cloudflare Workers",
        description=(
            "Write the files that host a view as a public app with no server: a GitHub Actions workflow that runs "
            "the pipeline on a cron and builds the view, and the wrangler.jsonc Cloudflare Workers serves it with. "
            "Prints the steps left. It contacts nothing and deploys nothing, unless --publish is there: then it also "
            "makes the GitHub repository, saves the Cloudflare secrets in it and pushes, after asking."
        ),
    )
    p.add_argument("dir", nargs="?", default=".", help="the project folder (default: .)")
    p.add_argument("--view", metavar="VIEW", help="the view to publish (default: the project's only view)")
    p.add_argument("--name", metavar="NAME",
                   help="the Worker's name, the first part of the app's address (default: from the folder's name)")
    p.add_argument("--cron", default=DEFAULT_CRON, metavar="CRON",
                   help=f'when to refresh the data, in UTC (default: "{DEFAULT_CRON}", Mondays at 08:17)')
    p.add_argument("--force", action="store_true", help="overwrite the two files when they are there and differ")
    p.add_argument("--publish", action="store_true",
                   help="also put the project on GitHub and start the deploy, with git and the GitHub CLI (gh)")
    p.add_argument("--repo", metavar="[OWNER/]NAME",
                   help="with --publish: the repository to make, for a project that has none (default: the app's name)")
    p.add_argument("--public-repo", action="store_true",
                   help="with --publish: make that repository public (default: private; the app is public either way)")
    p.add_argument("--yes", action="store_true", help="with --publish: do not ask before publishing")
    p.set_defaults(fn=cmd_cloudflare)


def _stop(message: str) -> SystemExit:
    return SystemExit(f"exuvia setup cloudflare: {message}")


def worker_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:63].strip("-") or "data-app"


def check_cron(cron: str) -> str:
    """A cron GitHub Actions takes: five plain fields. GitHub drops a workflow it can't parse without a word."""
    fields = cron.split()
    if len(fields) != 5 or not all(CRON_FIELD.fullmatch(f) for f in fields) or not croniter.is_valid(cron):
        raise _stop(f'--cron {cron!r} is not a five-field cron, e.g. "{DEFAULT_CRON}"')
    return " ".join(fields)


def wrangler_config(name: str) -> str:
    return WRANGLER.replace("@NAME@", name)


def workflow(view: str, *, cron: str = DEFAULT_CRON, branch: str = "main", folder: str = "", name: str = "") -> str:
    """The workflow; ``folder`` is the project's path in its repository when it is not the root."""
    title, group, defaults = "Refresh data and deploy app", "deploy", ""
    if folder:
        title, group = f"{title} ({name})", f"deploy-{name}"
        defaults = f"    defaults:\n      run:\n        working-directory: {json.dumps(folder)}\n"
    note = "# Every Monday at 08:17 UTC. GitHub is busiest on the hour." if cron == DEFAULT_CRON else "# In UTC."
    text = WORKFLOW
    for key, value in {
        "TITLE": title, "BRANCH": branch, "CRON_NOTE": note, "CRON": cron,
        "GROUP": group, "DEFAULTS": defaults, "VIEW": view,
    }.items():
        text = text.replace(f"@{key}@", value)
    return text


def _git(root: Path, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _pick_view(project: Project, wanted: str | None) -> str:
    views = [v for v in project.view_names() if NODE_NAME.match(v)]
    if wanted:
        if wanted not in views:
            raise _stop(f"no view {wanted!r} in views/" + (f" (there is {', '.join(views)})" if views else ""))
        return wanted
    if not views:
        raise _stop("this project has no view to publish: make one in views/<name>/ first")
    if len(views) > 1:
        raise _stop(f"which view? Pass --view with one of: {', '.join(views)}")
    return views[0]


def _reads(project: Project, view: str) -> list[str]:
    try:
        reads = json.loads((project.view_dir(view) / "view.json").read_text(encoding="utf-8")).get("reads")
    except (OSError, ValueError, AttributeError):
        return []
    return [r for r in reads if isinstance(r, str)] if isinstance(reads, list) else []


def _env_names(root: Path) -> list[str]:
    """The names, never the values, in the project's .env."""
    try:
        lines = (root / ".env").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    names = (line.partition("=")[0].strip() for line in lines if "=" in line and not line.lstrip().startswith("#"))
    return [n for n in names if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n)]


def _ignore(path: Path) -> str:
    """Add what a deploy leaves behind to .gitignore, keeping what is there and its line endings. Says what it did."""
    there = path.exists()
    text = path.read_bytes().decode("utf-8") if there else ""
    eol = "\r\n" if "\r\n" in text else "\n"
    have = {line.strip().strip("/") for line in text.splitlines()}
    missing = [line for line in IGNORED if line.strip("/") not in have]
    if not missing:
        return "unchanged"
    text += eol if text and not text.endswith("\n") else ""
    path.write_bytes((text + "".join(line + eol for line in missing)).encode("utf-8"))
    return "updated" if there else "wrote"


# What a first push should not carry: these are asked about by name, not ignored in silence.
SECRET_FILE = re.compile(r"(^|/)(\.env(\.(?!example$|sample$|template$)[^/]*)?|[^/]*\.(pem|key|p12|pfx)|id_(rsa|ed25519|ecdsa))$")


def _run(cmd: list[str], cwd: Path, *, stdin: str | None = None, hint: str = "") -> str:
    """Run one step; its own error message is what the person sees when it fails."""
    done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, input=stdin)
    if done.returncode:
        why = (done.stderr or done.stdout).strip()
        raise _stop(f"`{' '.join(cmd[:3])}` failed: {why}" + (f"\n{hint}" if hint else "") + "\nRun it again to go on from here.")
    return done.stdout.strip()


def _slug(url: str) -> str:
    """``HOST/OWNER/NAME`` for gh, from a remote's address."""
    m = re.fullmatch(r"(?:(?:https?|ssh)://)?(?:[^@/]+@)?([^:/]+)(?::\d+(?=/))?[:/]([^/]+/[^/]+?)(?:\.git)?/?", url)
    if not m:
        raise _stop(f"the remote `origin` ({_no_password(url)}) is not a GitHub repository")
    return f"{m[1]}/{m[2]}"


def _no_password(url: str) -> str:
    return re.sub(r"//[^/@]*@", "//", url)


def _changes(repo: Path) -> list[str]:
    out = subprocess.run(
        ["git", "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames"],
        cwd=repo, capture_output=True, text=True,
    ).stdout
    return [entry[3:] for entry in out.split("\0") if len(entry) > 3]


class _Publish:
    """The steps after the files: look at everything first, then ask, then act."""

    def __init__(self, args: argparse.Namespace, repo: Path, *, is_repo: bool, origin: str, branch: str, name: str,
                 flow: str) -> None:
        self.flow = flow
        self.repo, self.is_repo, self.branch = repo, is_repo, branch
        for tool, where in (("git", "https://git-scm.com"), ("gh", "https://cli.github.com")):
            if not shutil.which(tool):
                raise _stop(f"--publish needs `{tool}` ({where}): nothing was written")
        self.slug = _slug(origin) if origin else ""
        self.visibility = "public" if args.public_repo else "private"
        self.new_name = args.repo or name
        if self.slug:
            if args.repo or args.public_repo:
                raise _stop(f"this project is already in {self.slug}: --repo and --public-repo are for a new repository")
            here = _git(repo, "symbolic-ref", "--short", "HEAD")
            if here != branch:
                raise _stop(f"the workflow deploys from {branch}, and this checkout is on {here or 'no branch'}: "
                            f"switch to {branch} first. Nothing was written")
            seen = _run(["gh", "repo", "view", self.slug, "--json", "visibility"], repo)
            self.visibility = str(json.loads(seen)["visibility"]).lower()
            have = {s["name"] for s in json.loads(_run(["gh", "secret", "list", "-R", self.slug, "--json", "name"], repo))}
        else:
            if not re.fullmatch(r"([A-Za-z0-9-]+/)?[A-Za-z0-9._-]+", self.new_name):
                raise _stop(f"--repo {self.new_name!r} must be NAME or OWNER/NAME")
            _run(["gh", "auth", "status"], repo, hint="Sign in with `gh auth login`.")
            have = set()
        self.missing = [name for name in SECRETS if name not in have]
        if not sys.stdin.isatty():
            if not args.yes:
                raise _stop("--publish asks before it publishes: run it in a terminal, or pass --yes. Nothing was written")
            unset = [name for name in self.missing if not os.environ.get(name, "").strip()]
            if unset:
                raise _stop(f"no terminal to ask for {' and '.join(unset)}: set it in the environment. Nothing was written")

    def files(self, written: list[Path]) -> list[str]:
        """What the commit holds: the whole project in a new repository, only this command's files in one you have."""
        if self.slug:
            mine = {p.relative_to(self.repo).as_posix() for p in written}
            return [p for p in _changes(self.repo) if p in mine]
        return _changes(self.repo)

    def go(self, written: list[Path], view: str, yes: bool) -> None:
        if not self.is_repo:
            _run(["git", "init", "-b", self.branch], self.repo)
        files = self.files(written)
        if not self.slug:
            tracked = _git(self.repo, "ls-files").splitlines()
            risky = sorted({p for p in [*files, *tracked] if SECRET_FILE.search(p)})
            if risky:
                raise _stop(f"{', '.join(risky)} would go to GitHub and may hold a secret: add it to .gitignore "
                            "(and `git rm --cached` it if it is committed), then run this again. Nothing was published")
        # Empty when origin has no such branch yet: a first push that never got through.
        ahead = _git(self.repo, "rev-list", "--count", f"origin/{self.branch}..HEAD") if self.slug else ""
        if not files and ahead == "0":
            # Nothing to push starts no deploy, so don't ask, and don't say one is running.
            for name in self.missing:
                self._secret(name)
            print(f"\nAlready published: {self.slug} has everything, so there is nothing to push and no deploy started.\n"
                  f"To deploy again now: gh workflow run {self.flow} -R {self.slug} --ref {self.branch}")
            return
        first = not self.slug
        if self.slug:
            print(f"\nThis will push {self.branch} to {self.slug} ({self.visibility}).")
        else:
            print(f"\nThis will make the {self.visibility} GitHub repository {self.new_name} and push {self.branch} to it.")
        print(f"Files to commit ({len(files)}):" if files else "Nothing new to commit.")
        for p in files[:15]:
            print(f"  {p}")
        if len(files) > 15:
            print(f"  ... and {len(files) - 15} more")
        if ahead not in ("", "0"):
            print(f"Commits you have not pushed yet go too: {ahead}.")
        print(f"The push deploys {view} as a public app.")
        if not yes and input("Publish? [y/N] ").strip().lower() not in ("y", "yes"):
            raise _stop("not published. The files above are written, and nothing left this machine")

        if files:
            _run(["git", "add", "--", *files], self.repo)
            _run(["git", "commit", "-m", "Deploy with GitHub Actions and Cloudflare", "--", *files], self.repo)
        if not self.slug:
            _run(["gh", "repo", "create", self.new_name, f"--{self.visibility}", "--source", str(self.repo),
                  "--remote", "origin"], self.repo)
            self.slug = _slug(_git(self.repo, "config", "remote.origin.url"))
            print(f"made  {self.slug}")
        for name in self.missing:
            self._secret(name)
        _run(["git", "push", "-u", "origin", self.branch], self.repo,
             hint="If it says the token has no `workflow` scope: `gh auth refresh -s workflow`.")
        print(f"\nPushed. The {'first ' if first else ''}deploy is starting: https://{self.slug}/actions\n"
              "The app's address is at the end of its deploy step's log.")

    def _secret(self, name: str) -> None:
        # From the environment over stdin, so it is never an argument; otherwise gh asks, without echo.
        cmd = ["gh", "secret", "set", name, "-R", self.slug]
        value = os.environ.get(name, "").strip()
        if value:
            _run(cmd, self.repo, stdin=value)
        else:
            what = {
                "CLOUDFLARE_API_TOKEN": "an API token with Workers Scripts: Edit (dash.cloudflare.com/profile/api-tokens)",
                "CLOUDFLARE_ACCOUNT_ID": "the account ID, on the Workers & Pages page (open it once: that sets up workers.dev)",
            }[name]
            print(f"\n{name}: {what}")
            if subprocess.run(cmd, cwd=self.repo).returncode:
                raise _stop(f"{name} was not saved, so nothing was pushed. Run it again to go on from here")
        print(f"saved  {name}")


def cmd_cloudflare(args: argparse.Namespace) -> None:
    root = Path(args.dir).resolve()
    if not (root / "nodes").is_dir():  # Project() makes the folders it does not find
        raise _stop(f"{root} is not an exuvia project (no nodes/)")
    project = Project(root)
    view = _pick_view(project, args.view)
    cron = check_cron(args.cron)
    name = args.name or worker_name(root.name)
    if not WORKER_NAME.fullmatch(name):
        raise _stop(f"--name {name!r} must be 1 to 63 of a-z, 0-9 and -, with no - at either end")

    top = _git(root, "rev-parse", "--show-toplevel")
    repo = Path(top).resolve() if top else root
    folder = root.relative_to(repo).as_posix() if root != repo and root.is_relative_to(repo) else ""
    origin = _git(repo, "config", "remote.origin.url") if top else ""
    if origin:
        branch = _git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").removeprefix("origin/")
    else:
        branch = _git(repo, "symbolic-ref", "--short", "HEAD") if top else ""
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", branch):
        branch = "main"

    flow = repo / ".github" / "workflows" / (f"deploy-{name}.yml" if folder else "deploy.yml")
    files = {
        root / "wrangler.jsonc": wrangler_config(name),
        flow: workflow(view, cron=cron, branch=branch, folder=folder, name=name),
    }
    # Look at everything before writing anything.
    for other in ("wrangler.json", "wrangler.toml"):
        if (root / other).exists():
            raise _stop(f"{other} is already here and Wrangler would read one of the two: nothing was written")
    differ = [p for p, text in files.items() if p.exists() and p.read_text(encoding="utf-8") != text]
    if differ and not args.force:
        names = " and ".join(p.relative_to(repo).as_posix() for p in differ)
        raise _stop(f"{names} already there with other contents: nothing was written. --force overwrites")

    if not args.publish and (args.repo or args.public_repo or args.yes):
        raise _stop("--repo, --public-repo and --yes go with --publish")
    publish = (
        _Publish(args, repo, is_repo=bool(top), origin=origin, branch=branch, name=name, flow=flow.name)
        if args.publish else None
    )

    for path, text in files.items():
        fresh = not path.exists() or path in differ
        if fresh:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        print(f"{'wrote' if fresh else 'unchanged'}  {path.relative_to(repo).as_posix()}")
    ignore = root / ".gitignore"
    print(f"{_ignore(ignore)}  {ignore.relative_to(repo).as_posix()}")

    reads = _reads(project, view)
    data = f" ({', '.join(reads)})" if reads else ""
    print(
        f"\nThe app will be public: anyone can open {view} and download the data behind it{data}.\n"
        f"It deploys as the Worker {name!r}, replacing any Worker of that name in your Cloudflare account."
    )
    if env := _env_names(root):
        print(
            f"\n.env is not pushed. If the pipeline needs {', '.join(env)}, save each as an Actions secret and pass it "
            f"with `env:` on the workflow's pipeline step."
        )
    if publish:
        publish.go([*files, ignore], view, args.yes)
        return
    print(
        "\nLeft to do (or let `--publish` do steps 3 and 4 with the GitHub CLI):\n"
        "1. Check the build here:\n"
        f"     exuvia run {args.dir}\n"
        f"     exuvia publish-view {args.dir} {view} --out {(Path(args.dir) / 'dist').as_posix()}\n"
        "2. In Cloudflare, open Workers & Pages once, and make an API token with Workers Scripts: Edit.\n"
        "3. In the GitHub repository, save the token and your account ID (each command asks for the value):\n"
        "     gh secret set CLOUDFLARE_API_TOKEN\n"
        "     gh secret set CLOUDFLARE_ACCOUNT_ID\n"
        f"4. Commit and push to {branch}. The app's address is at the end of the deploy step's log.\n"
        f"\nGuide: {GUIDE}"
    )
