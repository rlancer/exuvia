"""Static discovery of a exuvia project: node files -> typed graph.

Nothing here executes user code. Python nodes are parsed with ``ast``; SQL
nodes read a small ``-- key: value`` header and resolve dependencies by
matching referenced identifiers against the other node names.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import json
import os
import re
import shutil
import stat
import threading
import time
import unicodedata
from collections import deque
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, tzinfo
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from . import attach, destinations, filestamp, tablespec
from .keys import key_columns, on_duplicate_value

NODE_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
NODE_SUFFIXES = {".py": "python", ".sql": "sql"}
PARAM_TYPES = ("date", "string", "number", "boolean")

# Shared helper modules: plain Python under ``lib/`` that nodes import
# (``from lib.stats import weighted_corr``). They are the only project files
# besides nodes that the API, the agent and outside tools may write.
# A project's display name (exuvia.json `name`): what lists and the app bar
# show. Its id (the folder, the URL) never changes; the name can.
NAME_MAX = 100
_NAME_BAD = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")  # controls, line breaks, bidi overrides
# What a project is about, for the people who look for one on the hub's home
# page: a sentence or two (exuvia.json `description`) and its tags (`tags`),
# kept in lower case so that "Risk" and "risk" are one.
DESCRIPTION_MAX = 500
TAG_MAX = 30
TAGS_MAX = 12
HELPER_DIR = "lib"
HELPER_MAX_BYTES = 512 * 1024
_MODULE_PART = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Project documents: Markdown for people (the working plan, a decision log,
# open caveats) under ``docs/``, and a ``README.md`` at the root that says
# what the project is for. Versioned like code, read and written by the
# workbench, the API and the agent. ``AGENTS.md`` is not one: it is the
# agent's instructions, appended to its system prompt.
DOC_DIR = "docs"
README = "README.md"
DOC_MAX_BYTES = 512 * 1024
_DOC_PART = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")  # no leading dot: no `..`, no hidden files
# `[[node:risk_model]]`, `[[view:status_board]]`, `[[doc:plan]]`, optionally
# `[[node:risk_model|the risk model]]` for the words shown.
DOC_LINK = re.compile(r"\[\[(node|view|doc):([^\]|\n]+?)(?:\|([^\]\n]*))?\]\]")

# Views: custom UI over node outputs, one folder per view under ``views/``
# with a ``view.json`` manifest and source files. A view only reads the
# outputs of the nodes its manifest lists; nothing in it ever runs as compute.
VIEW_DIR = "views"
VIEW_MANIFEST = "view.json"
VIEW_RUNTIMES = ("react",)
VIEW_DEFAULT_ENTRY = "App.tsx"
# The files a view is made of: text the server compiles or serves,
VIEW_TEXT_SUFFIXES = (".tsx", ".ts", ".jsx", ".js", ".css", ".json", ".html", ".md", ".svg")
# and its assets: pictures, fonts, sounds and 3D models, by media type. Bytes on
# disk; wherever a view's file is text (the API, its saved versions, the frame
# it renders in) an asset is its data: URL (asset_text, asset_bytes).
VIEW_ASSETS = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".gif": "image/gif",
    ".woff2": "font/woff2",
    ".mp3": "audio/mpeg",
    ".glb": "model/gltf-binary",
}
VIEW_SUFFIXES = (*VIEW_TEXT_SUFFIXES, *VIEW_ASSETS)
VIEW_ENTRY_SUFFIXES = (".tsx", ".ts", ".jsx", ".js")
VIEW_FILE_MAX_BYTES = 512 * 1024
VIEW_ASSET_MAX_BYTES = 5 * 1024 * 1024  # one asset
VIEW_ASSETS_MAX_BYTES = 20 * 1024 * 1024  # all of one view's
VIEW_MANIFEST_KEYS = ("title", "description", "runtime", "entry", "reads", "edits", "docs", "actions", "canvas", "card", "publish")
# The picture a link to the published view unfurls with (`card` in view.json):
# the types every chat app and social site shows.
VIEW_CARD_SUFFIXES = (".png", ".jpg", ".jpeg")
# What a view may ask the page to do (`actions` in view.json), by the name of
# the `exuvia` function that asks. The page does each in its own UI, after a
# click in the view, and only for someone allowed to. A project action declared
# under ``actions/<name>.py`` is allowed by listing ``"action:<name>"``.
VIEW_ACTIONS = ("copyLink", "share", "run", "openExternal", "connect", "ask")
ACTION_DIR = "actions"
ACTION_PREFIX = "action:"
ACTION_TIMEOUT_MAX = 300.0
ACTION_CONFIRM_MAX = 300


def is_view_action(entry: Any) -> bool:
    """Whether ``entry`` is a valid ``actions`` entry in ``view.json``."""
    if not isinstance(entry, str):
        return False
    if entry in VIEW_ACTIONS:
        return True
    if entry.startswith(ACTION_PREFIX):
        return bool(NODE_NAME.match(entry[len(ACTION_PREFIX) :]))
    return False
# A view pinned on the canvas (``"canvas": true`` or ``{"width", "height"}``)
# renders live in a card of this size, in pixels, unless it names its own.
VIEW_CANVAS_DEFAULT = {"width": 560, "height": 360}
VIEW_CANVAS_LIMITS = {"width": (280, 1600), "height": (180, 1200)}
_VIEW_PART = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")  # no leading dot: no `..`, no hidden files
_VIEW_SKIP = {"node_modules", "__pycache__"}

PYTHON_TEMPLATE = '''"""{description}"""
import exuvia


@exuvia.node()
def {name}({params}):
    import pandas as pd

    return pd.DataFrame()
'''

SQL_TEMPLATE = """-- {description}
-- schedule:
select 1 as x
"""


@dataclass
class Node:
    name: str
    kind: str  # "python" | "sql"
    path: str  # relative to project root
    deps: list[str] = field(default_factory=list)
    description: str = ""
    schedule: str | None = None
    cascade: bool = True
    retries: int = 0  # extra attempts after a failed run
    retry_delay: float = 30.0  # seconds before the first retry; doubles each time
    overlap: str = "queue"  # a fire while the node runs: "queue" it or "skip" it
    timeout: float | None = None  # seconds an attempt may take; None: EXUVIA_RUN_TIMEOUT
    memory_mb: float | None = None  # MB of memory a run may use; None: EXUVIA_RUN_MEMORY_MB
    cpu_seconds: float | None = None  # seconds of CPU time it may use; None: EXUVIA_RUN_CPU_SECONDS
    chart: dict[str, Any] | None = None
    tags: list[str] = field(default_factory=list)
    params: list[str] = field(default_factory=list)  # run parameters this node reads
    # The column its output is partitioned by (partitioned.py): each run's
    # rows replace the partitions they hold, and every other one is kept.
    partition_by: str | None = None
    # The columns that identify a row of its output (keys.py): every output
    # is checked to hold no null in them and no key twice before it is
    # stored. on_duplicate "last" keeps the last row for a repeated key.
    key: list[str] = field(default_factory=list)
    on_duplicate: str = "error"
    # A partitioned node with a key: a run's rows update or insert by key into
    # the partitions they hold, and the stored rows they don't name stay.
    merge: bool = False
    # Its output is uploaded (``exuvia push``), never computed here: for data
    # only another machine has or can read, such as a licensed terminal's.
    push: bool = False
    # A folder of files people add in the workbench (folders.py): a push node
    # whose output lists them, one row a file.
    files: bool = False
    # A table people fill in (tables.py): a push node whose output is the rows
    # they entered. How it is declared, as tablespec.parse gives it.
    editable: dict[str, Any] | None = None
    # Optional declared table schema ({column: type_name}) checked on push (#740).
    schema: dict[str, str] | None = None
    # The label of the runners (``exuvia runner --label``) that run it on
    # someone's own machine instead of the project's executor (runners.py).
    runs_on: str | None = None
    # A live node re-runs when a view that depends on it is opened, and the
    # view shows its last output until the new one lands. None: not live;
    # otherwise how many seconds an output stays recent enough not to re-run
    # (0, from ``live=True``: every time).
    live: float | None = None
    # What a SQL node attaches before it runs (attach.py), by the name its
    # SQL reads it under: a DuckDB attach target or a connector.
    attach: dict[str, str] = field(default_factory=dict)
    # Storage mode for SQL nodes: "parquet" (default, full output stored) or
    # "view" (bypass full storage; save a 200-row preview sample and push
    # downstream queries live through a DuckDB TEMP VIEW).
    store: str = "parquet"
    connection: str | None = None  # SQL source read by the hub
    # "<destination>:<table>": where each new output is published after it
    # is stored (publishing.py, destinations.py).
    publish: str | None = None
    # Declarative document search index config (search_index.py).
    search: dict[str, Any] | None = None
    schedule_source: str | None = None  # "code" | "config" (exuvia.json `schedules`)
    # The stage it belongs to on the canvas (exuvia.json `stages`). Kept out
    # of the node file so arranging nodes in stages never changes their code hash.
    stage: str | None = None
    helpers: list[str] = field(default_factory=list)  # lib/ files it imports, directly or not
    code_hash: str = ""  # the node file plus every helper it imports
    # The same with descriptions taken out (docstrings; a SQL node's leading
    # `--` description lines): what freshness compares, so rewriting a
    # description doesn't make the node stale. See ``logic_text``.
    logic_hash: str = ""
    parse_error: str | None = None
    line: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class View:
    """A view folder as read from disk. ``files`` are paths relative to the
    folder; ``hash`` covers every one of them (name and content)."""

    name: str
    path: str  # views/<name>, relative to the project root
    title: str = ""
    description: str = ""
    runtime: str = "react"
    entry: str = VIEW_DEFAULT_ENTRY
    reads: list[str] = field(default_factory=list)  # nodes whose outputs it reads
    # Editable tables (tables.py) it shows the editor of: the only ones a person can change the rows of in it.
    edits: list[str] = field(default_factory=list)
    # Project documents whose Markdown it reads (`useDoc`), by short name: README, plan, research/notes.
    docs: list[str] = field(default_factory=list)
    # What it may ask the page to do (VIEW_ACTIONS): copyLink, share, run, ask.
    actions: list[str] = field(default_factory=list)
    # Pinned on the canvas: rendered live in a card of this size. None: the
    # canvas shows it as a small card under the nodes it reads.
    canvas: dict[str, int] | None = None
    # The picture among its files that a link to it unfurls with, once published.
    card: str | None = None
    # Static/edge publish target config for automatic post-run data-only refreshes.
    publish: dict[str, Any] | None = None
    files: list[str] = field(default_factory=list)
    hash: str = ""
    parse_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Stage:
    """A step of the graph on the canvas: a name, what it is for and the
    nodes in it (``exuvia.json`` ``stages``). ``missing`` lists nodes it
    names that do not exist (any more); ``problem`` says what else is wrong."""

    name: str
    title: str = ""
    description: str = ""
    nodes: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    problem: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ActionParam:
    """One argument of a declared project action (``actions/<name>.py``)."""

    name: str
    type: str = "any"  # "string" | "integer" | "number" | "boolean" | "object" | "array" | "any"
    required: bool = True
    default: Any = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Action:
    """A declared project action under ``actions/<name>.py``."""

    name: str
    path: str
    description: str = ""
    params: list[ActionParam] = field(default_factory=list)
    confirm: str | None = None
    human_only: bool = True
    refreshes: list[str] = field(default_factory=list)
    timeout: float = 30.0
    parse_error: str | None = None
    line: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Graph:
    nodes: dict[str, Node]
    views: dict[str, View] = field(default_factory=dict)
    stages: dict[str, Stage] = field(default_factory=dict)
    actions: dict[str, Action] = field(default_factory=dict)
    # Built on first use: a graph's nodes and their deps do not change once
    # Project.load returns it (a change loads a new Graph). Without them,
    # downstream() scanned every node and effective_params() walked every
    # ancestor, so status() and topo_order() were quadratic in the nodes.
    _children: dict[str, list[str]] | None = field(default=None, init=False, repr=False, compare=False)
    _readers: dict[str, list[str]] | None = field(default=None, init=False, repr=False, compare=False)
    _params: dict[str, frozenset[str]] = field(default_factory=dict, init=False, repr=False, compare=False)

    def readers(self, name: str) -> list[str]:
        """Views that read node ``name``'s output."""
        if self._readers is None:
            by_node: dict[str, list[str]] = {}
            for v in self.views.values():
                for r in dict.fromkeys(v.reads):
                    by_node.setdefault(r, []).append(v.name)
            for names in by_node.values():
                names.sort()
            self._readers = by_node
        return list(self._readers.get(name, ()))

    def upstream(self, name: str) -> list[str]:
        return [d for d in self.nodes[name].deps if d in self.nodes]

    def downstream(self, name: str) -> list[str]:
        if self._children is None:
            children: dict[str, list[str]] = {}
            for n in self.nodes.values():
                for d in dict.fromkeys(n.deps):
                    children.setdefault(d, []).append(n.name)
            self._children = children
        return list(self._children.get(name, ()))

    def ancestors(self, name: str) -> set[str]:
        out: set[str] = set()
        stack = list(self.upstream(name))
        while stack:
            cur = stack.pop()
            if cur not in out:
                out.add(cur)
                stack.extend(self.upstream(cur))
        return out

    def descendants(self, name: str) -> set[str]:
        out: set[str] = set()
        stack = list(self.downstream(name))
        while stack:
            cur = stack.pop()
            if cur not in out:
                out.add(cur)
                stack.extend(self.downstream(cur))
        return out

    def effective_params(self, name: str) -> list[str]:
        """Parameters that can change this node's output: its own plus every
        ancestor's. A node's outputs and history are kept per value of these.

        A partitioned node's own parameters don't count: each run (one per
        ``as_of``, say) adds its partitions to one output, which downstream
        nodes read whole."""
        if not self._params:
            # Every node's at once, upstream first: a node's are its own and
            # its upstream nodes' (which already hold their ancestors').
            try:
                order = self.topo_order()
            except ValueError:  # a cycle: walk the ancestors each time
                order = []
            for n in order:
                node = self.nodes[n]
                names = set() if node.partition_by else set(node.params)
                for d in self.upstream(n):
                    names |= self._params[d]
                self._params[n] = frozenset(names)
        if name in self._params:
            return sorted(self._params[name])
        names: set[str] = set()
        for n in {name} | self.ancestors(name):
            if not self.nodes[n].partition_by:
                names.update(self.nodes[n].params)
        return sorted(names)

    def topo_order(self, subset: set[str] | None = None) -> list[str]:
        """Kahn's algorithm. Raises ValueError on a cycle."""
        names = set(self.nodes) if subset is None else set(subset)
        indeg = {n: sum(1 for d in self.upstream(n) if d in names) for n in names}
        ready = deque(sorted(n for n, k in indeg.items() if k == 0))
        order: list[str] = []
        while ready:
            cur = ready.popleft()
            order.append(cur)
            for child in sorted(self.downstream(cur)):
                if child in indeg:
                    indeg[child] -= 1
                    if indeg[child] == 0:
                        ready.append(child)
        if len(order) != len(names):
            cyclic = sorted(names - set(order))
            raise ValueError(f"cycle between: {', '.join(cyclic)}")
        return order

    def cycle_members(self) -> set[str]:
        try:
            self.topo_order()
            return set()
        except ValueError:
            return {n for n in self.nodes if n in self.ancestors(n)}



def clean_name(name: str) -> str:
    """A display name as it is stored: without the spaces around it. Empty
    means none (the project shows its id). ValueError for one longer than
    NAME_MAX or with a line break or other control character in it."""
    name = name.strip()
    if all(unicodedata.category(c) in ("Cf", "Zs") for c in name):  # nothing visible (U+200B, U+FEFF): none
        return ""
    if _NAME_BAD.search(name):
        raise ValueError("a project name is one line, without tabs or control characters")
    if len(name) > NAME_MAX:
        raise ValueError(f"a project name is at most {NAME_MAX} characters (this one is {len(name)})")
    return name


def clean_description(text: str) -> str:
    """A project's description as it is stored: one paragraph, its line breaks
    and runs of spaces made single spaces. ValueError for one longer than
    DESCRIPTION_MAX or with a control character in it."""
    text = " ".join(text.split())
    if _NAME_BAD.search(text):
        raise ValueError("a project description is plain text, without control characters")
    if len(text) > DESCRIPTION_MAX:
        raise ValueError(f"a project description is at most {DESCRIPTION_MAX} characters (this one is {len(text)})")
    return text


def clean_tags(tags: list[str]) -> list[str]:
    """A project's tags as they are stored: lower case, without a leading
    ``#``, each once, in the order given. ValueError for one longer than
    TAG_MAX or with a comma or control character in it, and for more than
    TAGS_MAX of them."""
    out: list[str] = []
    for raw in tags:
        tag = " ".join(raw.split()).lstrip("#").strip().lower()
        if not tag or tag in out:
            continue
        if "," in tag or _NAME_BAD.search(tag):
            raise ValueError("a tag has no commas or control characters")
        if len(tag) > TAG_MAX:
            raise ValueError(f"a tag is at most {TAG_MAX} characters ({tag!r} is {len(tag)})")
        out.append(tag)
    if len(out) > TAGS_MAX:
        raise ValueError(f"a project has at most {TAGS_MAX} tags (these are {len(out)})")
    return out


def is_link(path: str | Path) -> bool:
    """Whether ``path`` is a symlink or, on Windows, a junction: a link to a
    folder that anyone may make, and that ``Path.is_symlink`` and the standard
    library's walks take for a plain folder."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or (
        os.name == "nt" and st.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    )


class Project:
    """A exuvia project rooted at a directory containing ``nodes/``."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.nodes_dir = self.root / "nodes"
        self.actions_dir = self.root / ACTION_DIR
        self.lib_dir = self.root / HELPER_DIR
        self.views_dir = self.root / VIEW_DIR
        self.docs_dir = self.root / DOC_DIR
        self.state_dir = self.root / ".exuvia"
        self.nodes_dir.mkdir(parents=True, exist_ok=True)
        # Both exist so the file watcher can watch them.
        self.lib_dir.mkdir(parents=True, exist_ok=True)
        self.views_dir.mkdir(parents=True, exist_ok=True)
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.config = self._load_config()
        # load()'s last graph, the stamp of the files it was parsed from, and the config it read.
        self._loaded: tuple[tuple[filestamp.Stamp, ...], Graph, dict[str, Any]] | None = None

    @property
    def name(self) -> str:
        return self.config.get("name") or self.root.name

    @property
    def description(self) -> str:
        """What the project is about, as set in ``exuvia.json``; empty when it
        is not set, or a hand edit left something that can't be shown."""
        try:
            return clean_description(self.config.get("description") or "")
        except (ValueError, AttributeError):
            return ""

    @property
    def tags(self) -> list[str]:
        """The project's tags (``exuvia.json`` ``tags``), without what a hand
        edit left there that is not one."""
        raw = self.config.get("tags")
        out: list[str] = []
        for t in raw if isinstance(raw, list) else []:
            try:
                out = clean_tags([*out, t])
            except (ValueError, AttributeError):
                continue
        return out

    def _load_config(self) -> dict[str, Any]:
        cfg = self.root / "exuvia.json"
        if cfg.exists():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                return {}
        return {}

    def update_config(self, mutate: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        """Read-modify-write ``exuvia.json``: the settings the UI and agent can
        change (name, timezone, params, schedule overrides)."""
        cfg = self._load_config()
        mutate(cfg)
        text = json.dumps(cfg, indent=2) + "\n"
        (self.root / "exuvia.json").write_text(text, encoding="utf-8", newline="\n")
        self.config = cfg
        return cfg

    # -- settings --------------------------------------------------------
    @property
    def tz(self) -> tzinfo | None:
        """Timezone for cron schedules and "today" (``exuvia.json`` ``timezone``,
        an IANA name). None means the host's local time."""
        name = self.config.get("timezone")
        if not name:
            return None
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            return ZoneInfo(str(name))
        except (ZoneInfoNotFoundError, ValueError):
            return None

    def today(self) -> str:
        return datetime.now(self.tz).date().isoformat()

    @property
    def params(self) -> dict[str, dict[str, Any]]:
        """Declared run parameters: ``{name: {type, default, description}}``."""
        out: dict[str, dict[str, Any]] = {}
        raw = self.config.get("params")
        if not isinstance(raw, dict):
            return out
        for name, spec in raw.items():
            if not NODE_NAME.match(str(name)):
                continue
            spec = spec if isinstance(spec, dict) else {"default": spec}
            ptype = spec.get("type") if spec.get("type") in PARAM_TYPES else "string"
            out[name] = {
                "type": ptype,
                "default": spec.get("default"),
                "description": str(spec.get("description") or ""),
            }
        return out

    def resolve_params(self, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        """A concrete value for every declared parameter. A ``date`` whose value
        is ``"today"`` becomes today's date in the project timezone, so every
        run is pinned to a calendar day and can be replayed later."""
        specs = self.params
        overrides = overrides or {}
        unknown = sorted(set(overrides) - set(specs))
        if unknown:
            raise ValueError(f"unknown parameter(s): {', '.join(unknown)}")
        out: dict[str, Any] = {}
        for name, spec in specs.items():
            value = overrides.get(name)
            if value is None or value == "":
                value = spec["default"]
            out[name] = coerce_param(name, spec["type"], value, self.today)
        return out

    def instructions(self) -> str:
        """Project-specific notes for the agent: ``exuvia.json`` ``instructions``
        and/or an ``AGENTS.md`` next to it (data sources, conventions, helpers)."""
        parts = []
        text = self.config.get("instructions")
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
        notes = self.root / "AGENTS.md"
        if notes.is_file():
            parts.append(notes.read_text(encoding="utf-8").strip())
        return "\n\n".join(p for p in parts if p)

    # -- discovery -------------------------------------------------------
    def node_files(self) -> list[Path]:
        return sorted(
            p
            for p in self.nodes_dir.iterdir()
            if p.is_file() and p.suffix in NODE_SUFFIXES and not p.name.startswith("_")
        )

    def _load_stamp(self) -> tuple[filestamp.Stamp, ...]:
        """The stamp (filestamp.py) of every file and folder load() reads:
        exuvia.json, nodes/, lib/ and the view folders. A load that changes
        nothing costs these stats (a few ms for 300 nodes) instead of a parse."""
        out: list[filestamp.Stamp] = []

        def add(path: str) -> None:
            with suppress(OSError):
                out.append(filestamp.stamp(path))

        add(str(self.root / "exuvia.json"))
        add(str(self.nodes_dir))
        with suppress(OSError), os.scandir(self.nodes_dir) as it:
            for e in it:
                add(e.path)
        add(str(self.actions_dir))
        with suppress(OSError), os.scandir(self.actions_dir) as it:
            for e in it:
                add(e.path)
        for base, skip_top in ((self.lib_dir, False), (self.views_dir, True)):
            for dirpath, dirnames, filenames in os.walk(base):
                top = skip_top and dirpath == str(base)
                dirnames[:] = [
                    d for d in dirnames
                    if d not in _VIEW_SKIP and (not d.startswith(".") if top or base == self.lib_dir else _VIEW_PART.match(d))
                ]
                add(dirpath)
                for f in filenames:
                    add(os.path.join(dirpath, f))
        return tuple(out)

    def load(self) -> Graph:
        """The project's graph as its files are now. Parsed again only when
        one of them changed (_load_stamp): Workspace loads at the start of
        every run, push, cascade and tick, on the event loop. Nothing changes a
        Graph once returned, so an unchanged project gets the same one back."""
        now = time.time_ns()
        stamp = self._load_stamp()
        kept = self._loaded
        if kept is not None and kept[0] == stamp:
            self.config = kept[2]
            return kept[1]
        graph = self._parse_all()
        self._loaded = (stamp, graph, self.config) if filestamp.settled(stamp, now) else None
        return graph

    def _parse_all(self) -> Graph:
        self.config = self._load_config()  # picks up hand edits to exuvia.json
        raw: dict[str, Node] = {}
        sql_texts: dict[str, str] = {}
        helper_cache: dict[Path, tuple[str, set[str], ast.AST | None]] = {}
        helper_logic: dict[str, str] = {}
        for path in self.node_files():
            n, text, tree, logic_src = _parse_node_full(path, self.root)
            if n.kind == "python":
                # A helper edit changes what the node computes, so the node's
                # code hash covers every lib/ file it imports.
                n.helpers = self.helper_deps(text, helper_cache, tree=tree)
                if n.helpers:
                    n.code_hash = _hash(
                        text + "".join(f"\0{rel}\0{helper_cache[self.root / rel][0]}" for rel in n.helpers)
                    )
                    for rel in n.helpers:
                        if rel not in helper_logic:
                            h_text, _, h_tree = helper_cache[self.root / rel]
                            h_norm = h_text.replace("\r\n", "\n").replace("\r", "\n")
                            helper_logic[rel] = _python_logic_ast(h_norm, h_tree) if h_tree is not None else h_norm
                    base_logic = logic_src if logic_src is not None else python_logic(text)
                    n.logic_hash = _hash(
                        base_logic + "".join(f"\0{rel}\0{helper_logic[rel]}" for rel in n.helpers)
                    )
            elif n.parse_error is None:
                sql_texts[n.name] = text
            raw[n.name] = n
        # SQL deps can only be resolved once every node name is known.
        names = set(raw)
        for n in raw.values():
            if n.kind == "sql" and n.parse_error is None and not n.connection:
                n.deps = sql_deps(sql_texts[n.name], names - {n.name}, set(n.attach))
        graph = Graph(raw)
        for name in graph.cycle_members():
            graph.nodes[name].parse_error = "Dependency cycle: this node (indirectly) depends on itself."
        declared = self.params
        overrides = self.config.get("schedules")
        for n in graph.nodes.values():
            missing = [d for d in n.deps if d not in names]
            if missing and n.parse_error is None:
                n.parse_error = f"Unknown upstream node(s): {', '.join(missing)}"
            if n.runs_on and n.deps and not missing and n.parse_error is None:
                n.parse_error = _runs_on_deps_error(n, graph.nodes)
            clash = sorted(a for a in n.attach if a.lower() in names)
            if clash and n.parse_error is None:
                n.parse_error = (
                    f"`attach`: {', '.join(clash)} is also a node's name, and the SQL reads both the same way. "
                    "Attach it under another name."
                )
            unknown = [p for p in n.params if p not in declared]
            if unknown and n.parse_error is None:
                n.parse_error = (
                    f"Unknown parameter(s): {', '.join(unknown)}. Declare them under `params` in exuvia.json."
                )
            if n.schedule:
                n.schedule_source = "code"
            # A schedule set from the UI lives in exuvia.json and wins over the
            # one in code; an empty string turns a code schedule off.
            if isinstance(overrides, dict) and n.name in overrides and not n.push:
                n.schedule = str(overrides[n.name] or "").strip() or None
                n.schedule_source = "config"
                if n.schedule and n.parse_error is None:
                    try:
                        _validate_cron(n.schedule)
                    except ValueError as e:
                        n.parse_error = str(e)
        graph.stages = self.parse_stages(graph.nodes)
        graph.actions = {}
        for path in self.action_files():
            act = parse_action(path, self.root)
            if act.parse_error is None and act.refreshes:
                unknown_ref = [r for r in act.refreshes if r not in names]
                if unknown_ref:
                    act.parse_error = f"Refreshes unknown node(s): {', '.join(unknown_ref)}."
            graph.actions[act.name] = act
        action_names = set(graph.actions)
        graph.views = {
            v.name: v for v in (self.parse_view(name, graph.nodes, action_names) for name in self.view_names())
        }
        return graph

    def parse_stages(self, nodes: dict[str, Node]) -> dict[str, Stage]:
        """The canvas's stages from ``exuvia.json`` ``stages``, in the order
        written, and each node's ``stage``. A node named by two stages is in
        the first; the second reports it. A stage that is malformed is listed
        with its ``problem`` and holds nothing."""
        raw = self.config.get("stages")
        out: dict[str, Stage] = {}
        if not isinstance(raw, dict):
            return out
        for name, spec in raw.items():
            stage = Stage(name=str(name), title=str(name))
            out[stage.name] = stage
            clean, problem = check_stage(name, spec)
            if problem:
                stage.problem = problem
                continue
            stage.title, stage.description = clean["title"] or stage.name, clean["description"]
            taken: list[str] = []
            for n in clean["nodes"]:
                node = nodes.get(n)
                if node is None:
                    stage.missing.append(n)
                elif node.stage is not None:
                    taken.append(f"{n} (in {node.stage})")
                else:
                    node.stage = stage.name
                    stage.nodes.append(n)
            if taken:
                stage.problem = f"Already in another stage: {', '.join(taken)}."
        return out

    def path_for(self, name: str) -> Path | None:
        for suffix in NODE_SUFFIXES:
            p = self.nodes_dir / f"{name}{suffix}"
            if p.exists():
                return p
        return None

    def source(self, name: str) -> str:
        p = self.path_for(name)
        if p is None:
            raise KeyError(name)
        return p.read_text(encoding="utf-8")

    # -- mutation (UI + agent) ------------------------------------------
    def write_node(self, name: str, source: str, kind: str | None = None) -> Path:
        if not NODE_NAME.match(name):
            raise ValueError("Node names must be snake_case identifiers (a-z, 0-9, _).")
        existing = self.path_for(name)
        if kind is None:
            kind = NODE_SUFFIXES[existing.suffix] if existing else "python"
        if kind not in NODE_SUFFIXES.values():
            # Not .sql by default: write_node(name, "python", source) once wrote the word python as SQL (#442).
            raise ValueError(f"A node's kind is python or sql, not {str(kind)[:40]!r}.")
        suffix = ".py" if kind == "python" else ".sql"
        target = self.nodes_dir / f"{name}{suffix}"
        if existing and existing != target:
            existing.unlink()  # kind changed: python <-> sql
        target.write_text(source, encoding="utf-8", newline="\n")
        return target

    def delete_node(self, name: str) -> None:
        p = self.path_for(name)
        if p is None:
            raise KeyError(name)
        p.unlink()

    # -- helper files (lib/**/*.py) ----------------------------------------
    def helper_path(self, rel: str) -> Path:
        """The file for a helper path such as ``lib/stats.py`` or
        ``lib/vol/surface.py``. Raises ValueError for anything that is not an
        importable ``.py`` module path under ``lib/`` (traversal, absolute
        paths, other extensions, node files, symlinks out of ``lib/``)."""
        parts = rel.split("/") if isinstance(rel, str) else []
        if len(parts) < 2 or parts[0] != HELPER_DIR or len(parts) > 8:
            raise ValueError(f"helper files live under {HELPER_DIR}/, e.g. {HELPER_DIR}/stats.py")
        *dirs, filename = parts[1:]
        stem, dot, ext = filename.rpartition(".")
        if not dot or ext != "py" or not all(_MODULE_PART.match(p) for p in [*dirs, stem]):
            raise ValueError(
                f"helper paths are importable Python modules: {HELPER_DIR}/<name>.py or "
                f"{HELPER_DIR}/<package>/<name>.py (letters, digits and _ only)"
            )
        path = self.root.joinpath(*parts)
        if not path.resolve().is_relative_to(self.lib_dir):
            raise ValueError(f"{rel} resolves outside {HELPER_DIR}/")
        return path

    def helper_files(self) -> list[str]:
        """Every helper module, as project-relative POSIX paths."""
        out = []
        for p in sorted(self.lib_dir.rglob("*.py")) if self.lib_dir.is_dir() else []:
            rel = p.relative_to(self.root).as_posix()
            try:
                self.helper_path(rel)
            except ValueError:
                continue
            if p.is_file():
                out.append(rel)
        return out

    def read_helper(self, rel: str) -> str:
        p = self.helper_path(rel)
        if not p.is_file():
            raise KeyError(rel)
        return p.read_text(encoding="utf-8")

    def write_helper(self, rel: str, source: str) -> Path:
        p = self.helper_path(rel)
        if len(source.encode("utf-8")) > HELPER_MAX_BYTES:
            raise ValueError(f"helper files are at most {HELPER_MAX_BYTES // 1024} KB")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(source, encoding="utf-8", newline="\n")
        return p

    def delete_helper(self, rel: str) -> None:
        p = self.helper_path(rel)
        if not p.is_file():
            raise KeyError(rel)
        p.unlink()
        parent = p.parent  # drop package directories the delete left empty
        while parent != self.lib_dir and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent

    # -- documents (README.md, docs/**/*.md) ----------------------------------
    def doc_file(self, ref: str) -> tuple[str, Path]:
        """The path a document reference names (see ``doc_path``) and its
        file. ValueError for a bad reference or a symlink out of the project."""
        rel = doc_path(ref)
        path = self.root / rel
        base = self.root if rel == README else self.docs_dir
        if not path.resolve().is_relative_to(base.resolve()):
            raise ValueError(f"{rel} resolves outside {'the project' if rel == README else DOC_DIR + '/'}")
        return rel, path

    def doc_files(self) -> list[str]:
        """Every document as a project-relative path: README.md first, then docs/ in order."""
        out = [README] if (self.root / README).is_file() else []
        for p in sorted(self.docs_dir.rglob("*.md")) if self.docs_dir.is_dir() else []:
            rel = p.relative_to(self.root).as_posix()
            try:
                if self.doc_file(rel)[0] == rel and p.is_file():
                    out.append(rel)
            except ValueError:
                continue
        return out

    def read_doc(self, ref: str) -> tuple[str, str]:
        """``(path, text)``; KeyError when there is no such document."""
        rel, path = self.doc_file(ref)
        if not path.is_file():
            raise KeyError(rel)
        return rel, path.read_text(encoding="utf-8")

    def write_doc(self, ref: str, text: str) -> str:
        rel, path = self.doc_file(ref)
        if not isinstance(text, str):
            raise ValueError("a document's text is a string")
        if len(text.encode("utf-8")) > DOC_MAX_BYTES:
            raise ValueError(f"documents are at most {DOC_MAX_BYTES // 1024} KB")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return rel

    def delete_doc(self, ref: str) -> str:
        rel, path = self.doc_file(ref)
        if not path.is_file():
            raise KeyError(rel)
        path.unlink()
        parent = path.parent  # drop folders under docs/ the delete left empty
        while parent != self.docs_dir and parent.is_relative_to(self.docs_dir) and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
        return rel

    def readme_summary(self) -> str:
        """The README's first paragraph, plain text; empty without one."""
        try:
            return doc_summary((self.root / README).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            return ""

    # -- views (views/<name>/...) ---------------------------------------------
    def view_names(self) -> list[str]:
        """Every folder under ``views/``. A badly named one is listed too (its
        view carries the error), the way a badly named node file is."""
        if not self.views_dir.is_dir():
            return []
        return sorted(
            p.name
            for p in self.views_dir.iterdir()
            if p.is_dir() and not p.name.startswith(".") and p.name not in _VIEW_SKIP
        )

    def view_dir(self, name: str) -> Path:
        if not isinstance(name, str) or not NODE_NAME.match(name):
            raise ValueError("View names must be snake_case identifiers (a-z, 0-9, _).")
        return self.views_dir / name

    def view_file_path(self, name: str, rel: str) -> Path:
        """The file for ``rel`` inside view ``name`` (``App.tsx``,
        ``components/Chart.tsx``). Raises ValueError for a bad view name and
        for anything but a plain relative path with an allowed extension:
        traversal, absolute paths, hidden files, symlinks out of the folder."""
        return _view_file(self.view_dir(name), rel)

    def view_files(self, name: str) -> list[str]:
        """The files view ``name`` is made of, relative to its folder. Files
        with other extensions or unsafe paths are not part of the view."""
        base = self.views_dir / name
        out: list[str] = []
        if not base.is_dir():
            return out
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if _VIEW_PART.match(d) and d not in _VIEW_SKIP]
            for f in filenames:
                rel = (Path(dirpath) / f).relative_to(base).as_posix()
                try:
                    _view_file(base, rel)
                except ValueError:
                    continue
                out.append(rel)
        return sorted(out)

    def all_view_files(self) -> list[tuple[str, str]]:
        """``(view name, project-relative path)`` for every file of every view."""
        return [(name, f"{VIEW_DIR}/{name}/{rel}") for name in self.view_names() for rel in self.view_files(name)]

    def action_files(self) -> list[Path]:
        """Declared action Python files under ``actions/``."""
        if not self.actions_dir.is_dir() or is_link(self.actions_dir):
            return []
        files = []
        for p in sorted(self.actions_dir.iterdir()):
            if p.suffix != ".py" or p.name.startswith(".") or p.name.startswith("_") or is_link(p) or not p.is_file():
                continue
            files.append(p)
        return files

    def parse_view(self, name: str, nodes: dict[str, Node], actions: set[str] | None = None) -> View:
        """Read one view folder statically. A missing or broken manifest, a
        missing entry file or a read of a node that does not exist is an error
        on the view; the view is listed all the same."""
        base = self.views_dir / name
        view = View(name=name, path=f"{VIEW_DIR}/{name}", title=name, files=self.view_files(name))
        h = hashlib.sha256()
        errors: list[str] = []
        assets = 0
        for rel in view.files:
            try:
                data = (base / rel).read_bytes()
            except OSError:
                continue  # removed mid-scan; the next reload sees it gone
            h.update(rel.encode() + b"\0" + hashlib.sha256(data).digest())
            if is_asset(rel):
                assets += len(data)
                if len(data) > VIEW_ASSET_MAX_BYTES:
                    errors.append(_asset_too_big(rel, len(data)))
        view.hash = h.hexdigest()[:16]
        if assets > VIEW_ASSETS_MAX_BYTES:
            errors.append(_assets_too_big(assets))
        if not NODE_NAME.match(name):
            errors.append("Folder name must be a snake_case identifier.")
        manifest = base / VIEW_MANIFEST
        raw: Any = None
        if VIEW_MANIFEST not in view.files:
            errors.append(f"Missing {VIEW_MANIFEST}.")
        else:
            try:
                raw = json.loads(manifest.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                errors.append(f"{VIEW_MANIFEST} is not valid JSON: {e}")
        if raw is not None:
            clean, problems = check_view_manifest(raw)
            errors += problems
            view.title = clean["title"] or name
            view.description = clean["description"]
            view.runtime = clean["runtime"]
            view.entry = clean["entry"]
            view.reads = clean["reads"]
            view.edits = clean["edits"]
            view.docs = clean["docs"]
            view.actions = clean["actions"]
            view.canvas = clean["canvas"]
            view.card = clean["card"]
            view.publish = clean["publish"]
        if not errors and view.entry not in view.files:
            errors.append(f"Entry file {view.entry} does not exist.")
        unknown = [r for r in view.reads if r not in nodes]
        if unknown:
            errors.append(f"Reads unknown node(s): {', '.join(unknown)}.")
        # A table whose own code has an error says so itself.
        if other := [n for n in view.edits if n not in nodes or not (nodes[n].editable or nodes[n].parse_error)]:
            errors.append(f"`edits` names what is not an editable table: {', '.join(other)}.")
        if actions is not None:
            unknown_actions = [
                a[len(ACTION_PREFIX) :]
                for a in view.actions
                if a.startswith(ACTION_PREFIX) and a[len(ACTION_PREFIX) :] not in actions
            ]
            if unknown_actions:
                errors.append(f"Declares unknown action(s): {', '.join(unknown_actions)}.")
        view.parse_error = " ".join(errors) or None
        return view

    def read_view_file(self, name: str, rel: str) -> str:
        """The text of a view's file; an asset's is its data: URL."""
        p = self.view_file_path(name, rel)
        if not p.is_file():
            raise KeyError(rel)
        return code_text(p, rel)

    def write_view_file(self, name: str, rel: str, source: str) -> Path:
        """Write one file of a view: its text, or an asset's data: URL."""
        p = self.view_file_path(name, rel)
        if is_asset(rel):
            data = asset_bytes(rel, source)
            if len(data) > VIEW_ASSET_MAX_BYTES:
                raise ValueError(_asset_too_big(rel, len(data)))
            base = self.view_dir(name)
            others = sum((base / f).stat().st_size for f in self.view_files(name) if is_asset(f) and f != rel)
            if others + len(data) > VIEW_ASSETS_MAX_BYTES:
                raise ValueError(f"{rel} not written: {_assets_too_big(others + len(data))}")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            return p
        if len(source.encode("utf-8")) > VIEW_FILE_MAX_BYTES:
            raise ValueError(f"view files are at most {VIEW_FILE_MAX_BYTES // 1024} KB")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(source, encoding="utf-8", newline="\n")
        return p

    def delete_view_file(self, name: str, rel: str) -> None:
        p = self.view_file_path(name, rel)
        if not p.is_file():
            raise KeyError(rel)
        p.unlink()
        base, parent = self.view_dir(name), p.parent  # drop directories the delete left empty
        while parent != base and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent

    def write_view_manifest(self, name: str, manifest: dict[str, Any]) -> Path:
        """Create or replace ``views/<name>/view.json``. Raises ValueError when
        the manifest is malformed; reads of nodes that do not exist yet are
        allowed (the view reports them until the nodes exist)."""
        base = self.view_dir(name)
        clean, problems = check_view_manifest(manifest)
        if problems:
            raise ValueError(" ".join(problems))
        clean["title"] = clean["title"] or name
        if not clean["edits"]:
            del clean["edits"]  # changes no table: leave the key out of the file
        if not clean["docs"]:
            del clean["docs"]  # reads no document: leave the key out of the file
        if not clean["actions"]:
            del clean["actions"]  # asks for nothing: leave the key out of the file
        if clean["canvas"] is None:
            del clean["canvas"]  # not pinned: leave the key out of the file
        elif clean["canvas"] == VIEW_CANVAS_DEFAULT:
            clean["canvas"] = True
        if clean["card"] is None:
            del clean["card"]  # no picture for its links: leave the key out of the file
        if clean["publish"] is None:
            del clean["publish"]  # no static publish target: leave the key out of the file
        p = self.view_file_path(name, VIEW_MANIFEST)
        base.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8", newline="\n")
        return p

    def delete_view(self, name: str) -> None:
        base = self.view_dir(name)
        if not base.is_dir() or is_link(base):
            raise KeyError(name)
        shutil.rmtree(base)

    def helper_deps(
        self,
        source: str,
        cache: dict[Path, tuple[str, set[str], ast.AST | None]] | None = None,
        *,
        tree: ast.AST | None = None,
    ) -> list[str]:
        """The ``lib/`` files a Python module imports, directly or through other
        helpers. Only static ``import`` / ``from … import`` statements count;
        ``cache`` maps a helper file to its text, imported module names and AST."""
        cache = {} if cache is None else cache
        if tree is None:
            try:
                tree = ast.parse(source)
            except SyntaxError:
                return []
        found: set[Path] = set()
        queue = [p for m in _imported_modules(tree, None) for p in self._module_files(m)]
        while queue:
            path = queue.pop()
            if path in found:
                continue
            found.add(path)
            if path not in cache:
                text = path.read_text(encoding="utf-8", errors="replace")
                package = ".".join(path.parent.relative_to(self.root).parts)
                try:
                    h_tree = ast.parse(text.replace("\r\n", "\n").replace("\r", "\n"))
                    cache[path] = (text, _imported_modules(h_tree, package), h_tree)
                except (SyntaxError, ValueError):
                    cache[path] = (text, set(), None)
            queue.extend(p for m in cache[path][1] for p in self._module_files(m))
        return sorted(p.relative_to(self.root).as_posix() for p in found)

    def _module_files(self, module: str) -> list[Path]:
        """Files Python runs to import ``module`` from ``lib/``: each package's
        ``__init__.py`` on the way, then the module itself."""
        parts = module.split(".")
        if parts[0] != HELPER_DIR or not all(_MODULE_PART.match(p) for p in parts):
            return []
        out = []
        for i in range(1, len(parts) + 1):
            base = self.root.joinpath(*parts[:i])
            if (base / "__init__.py").is_file():
                out.append(base / "__init__.py")
            elif i == len(parts) and base.with_name(base.name + ".py").is_file():
                out.append(base.with_name(base.name + ".py"))
        safe = []
        for p in out:
            try:
                self.helper_path(p.relative_to(self.root).as_posix())
            except ValueError:
                continue
            safe.append(p)
        return safe

    def template(self, name: str, kind: str, deps: list[str], description: str) -> str:
        if kind == "sql":
            src = SQL_TEMPLATE.format(description=description or name)
            if deps:
                src = src.replace("select 1 as x", f"select * from {deps[0]}")
            return src
        return PYTHON_TEMPLATE.format(
            name=name, params=", ".join(deps), description=description or name
        )


# -- parsing --------------------------------------------------------------
def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def parse_node(path: Path, root: Path) -> Node:
    return _parse_node_full(path, root)[0]


def _parse_node_full(path: Path, root: Path) -> tuple[Node, str, ast.AST | None, str | None]:
    kind = NODE_SUFFIXES[path.suffix]
    text = path.read_text(encoding="utf-8")
    node = Node(
        name=path.stem,
        kind=kind,
        path=path.relative_to(root).as_posix(),
        code_hash=_hash(text),
    )
    node.logic_hash = node.code_hash
    if not NODE_NAME.match(node.name):
        node.parse_error = "File name must be a snake_case identifier."
        return node, text, None, None
    if kind == "python":
        norm = text.replace("\r\n", "\n").replace("\r", "\n")
        try:
            tree = ast.parse(norm)
        except SyntaxError as e:
            node.logic_hash = _hash(norm)
            node.parse_error = f"SyntaxError line {e.lineno}: {e.msg}"
            node.line = e.lineno or 1
            return node, text, None, norm
        except ValueError as e:
            node.logic_hash = _hash(norm)
            node.parse_error = str(e)
            return node, text, None, norm
        logic_src = _python_logic_ast(norm, tree)
        node.logic_hash = _hash(logic_src)
        try:
            _parse_python(node, norm, tree=tree)
        except ValueError as e:
            node.parse_error = str(e)
        return node, text, tree, logic_src
    node.logic_hash = _hash(_sql_logic(text))
    try:
        _parse_sql(node, text)
    except ValueError as e:
        node.parse_error = str(e)
    return node, text, None, None


def same_code(run: dict[str, Any], node: Node) -> bool:
    """Whether ``run`` ran the code ``node`` has now, descriptions aside.
    Runs recorded before ``logic_hash`` existed compare the whole text."""
    if run.get("logic_hash"):
        return run["logic_hash"] == node.logic_hash
    return run.get("code_hash") == node.code_hash


def logic_text(kind: str, text: str) -> str:
    """A node file's text with its descriptions taken out, so an edit that
    only rewrites a description leaves it, and the node's ``logic_hash``,
    the same. Code, comments and formatting stay as written."""
    return python_logic(text) if kind == "python" else _sql_logic(text)


def python_logic(text: str) -> str:
    """Python source without its docstrings: the module's and every
    function's and class's. A docstring on lines of its own goes with those
    lines and any blank lines after it, so adding or removing one changes
    nothing either. Line endings become ``\n``. Source that doesn't parse
    comes back as it is."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return text
    return _python_logic_ast(text, tree)


def _python_logic_ast(text: str, tree: ast.AST) -> str:
    data = text.encode("utf-8")
    lines = data.split(b"\n")
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    cuts: list[tuple[int, int]] = []
    for owner in ast.walk(tree):
        if not isinstance(owner, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        first = owner.body[0] if owner.body else None
        if not (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
            and first.end_lineno is not None
            and first.end_col_offset is not None
        ):
            continue
        # AST lines count from 1; columns are UTF-8 byte offsets.
        top, bottom = first.lineno - 1, first.end_lineno - 1
        alone = not lines[top][: first.col_offset].strip() and not lines[bottom][first.end_col_offset :].strip()
        if alone:
            bottom += 1
            while bottom < len(lines) and not lines[bottom].strip():
                bottom += 1
            cuts.append((starts[top], min(starts[bottom], len(data))))
        else:  # `def f(): """Doc."""`, or `"""Doc."""; x = 1`
            cuts.append((starts[top] + first.col_offset, starts[bottom] + first.end_col_offset))
    out, at = [], 0
    for begin, end in sorted(cuts):
        if begin < at:
            continue
        out.append(data[at:begin])
        at = end
    out.append(data[at:])
    return b"".join(out).decode("utf-8")


def _sql_logic(text: str) -> str:
    """SQL without the description: the leading ``--`` lines that aren't a
    header setting (``-- schedule:``, ``-- chart:`` and the rest stay), and
    the blank lines among them."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    kept: list[str] = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith("--"):
            return "\n".join(kept + lines[i:])
        if _sql_setting(line) is not None:
            kept.append(line)
    return "\n".join(kept)


def sql_header(text: str) -> Node:
    """A SQL node's header settings, read as the graph reads them (the
    runner's view of ``attach``)."""
    node = Node(name="", kind="sql", path="")
    _parse_sql(node, text)
    return node


def _sql_setting(line: str) -> tuple[str, str] | None:
    """``(key, value)`` when a leading ``--`` line is a header setting such
    as ``-- schedule: 0 17 * * 1-5``; None when it is description."""
    m = _SQL_HEADER.match(line)
    if not m:
        return None
    key, val = m.group(1), m.group(2)
    if key in _SQL_SETTINGS or (key in _SQL_SETTINGS_WITH_VALUE and val):
        return key, val
    return None


def _is_node_decorator(dec: ast.expr) -> ast.Call | bool:
    target = dec.func if isinstance(dec, ast.Call) else dec
    is_node = (isinstance(target, ast.Attribute) and target.attr == "node") or (
        isinstance(target, ast.Name) and target.id == "node"
    )
    if not is_node:
        return False
    return dec if isinstance(dec, ast.Call) else True


def _parse_python(node: Node, text: str, *, tree: ast.AST | None = None) -> None:
    if tree is None:
        tree = ast.parse(text)
    fn: ast.FunctionDef | None = None
    call: ast.Call | bool = False
    for item in tree.body:
        if isinstance(item, ast.FunctionDef):
            for dec in item.decorator_list:
                found = _is_node_decorator(dec)
                if found:
                    fn, call = item, found
                    break
        if fn:
            break
    if fn is None:
        raise ValueError("No function decorated with @exuvia.node found.")
    node.line = fn.lineno
    table: dict[str, Any] = {}  # what only an editable table takes
    node.deps = [a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs]
    node.description = (ast.get_docstring(fn) or ast.get_docstring(tree) or "").strip()
    if isinstance(call, ast.Call):
        for kw in call.keywords:
            if kw.arg is None:
                continue
            try:
                value = ast.literal_eval(kw.value)
            except ValueError as e:
                raise ValueError(f"@exuvia.node({kw.arg}=...) must be a literal value.") from e
            if kw.arg in {"schedule", "cascade", "chart", "tags"}:
                setattr(node, kw.arg, value)
            elif kw.arg in RUN_OPTIONS:
                _set_run_option(node, kw.arg, value)
            elif kw.arg == "params":
                node.params = _param_names(value)
            elif kw.arg == "push":
                if not isinstance(value, bool):
                    raise ValueError(f"`push` must be True or False, not {value!r}.")
                node.push = value
            elif kw.arg == "files":
                if not isinstance(value, bool):
                    raise ValueError(f"`files` must be True or False, not {value!r}.")
                node.files = value
            elif kw.arg in ("editable", "rows_from", "apply", "agents"):
                if value is not None:
                    table[kw.arg] = value
            elif kw.arg == "schema":
                node.schema = _schema_value(value)
            elif kw.arg == "runs_on":
                node.runs_on = runs_on_label(value)
            elif kw.arg == "live":
                node.live = _live_value(value)
            elif kw.arg == "partition_by":
                node.partition_by = _partition_column(value)
            elif kw.arg == "key":
                node.key = key_columns(value)
            elif kw.arg == "on_duplicate":
                node.on_duplicate = on_duplicate_value(value)
            elif kw.arg == "merge":
                node.merge = _merge_value(value)
            elif kw.arg == "publish":
                node.publish = destinations.check_target(value) if value not in (None, "") else None
            elif kw.arg == "search":
                from .search_index import normalize_search_config

                node.search = normalize_search_config(value)
            elif kw.arg == "attach":
                raise ValueError(
                    "`attach` is for SQL nodes: a Python node attaches with DuckDB itself "
                    "(`con = duckdb.connect(); con.execute(\"ATTACH ...\")`), reading secrets from os.environ."
                )
    if node.files:
        _check_files(node)
    if table:
        _check_editable(node, table)
    _check_key(node)
    if node.push:
        _check_push(node)
    _check_runs_on(node)
    if node.schedule:
        _validate_cron(node.schedule)


def _check_key(node: Node) -> None:
    if node.on_duplicate != "error" and not node.key:
        raise ValueError("`on_duplicate` says what to do with rows that repeat a key: declare the `key` too.")
    if node.merge and not node.partition_by:
        raise ValueError("`merge` merges a run's rows into the partitions they hold: declare `partition_by` too.")
    if node.merge and not node.key:
        raise ValueError("`merge` updates or inserts rows by their key: declare the `key` too.")
    if node.publish and node.params and not node.partition_by:
        raise ValueError(
            "`publish` sends a node's output to one table, but this node keeps an output per value of its `params`. "
            "Partition it (`partition_by`), so every run fills one history, or drop `publish`."
        )


def _merge_value(value: Any) -> bool:
    """``merge``: True or False; from a SQL header, its text."""
    if isinstance(value, str):
        value = {"true": True, "yes": True, "on": True, "false": False, "no": False, "off": False, "": False}.get(
            value.strip().lower(), value
        )
    if not isinstance(value, bool):
        raise ValueError(f"`merge` must be True or False, not {value!r}.")
    return value


def _schema_value(value: Any) -> dict[str, str] | None:
    """``schema``: declared table schema as ``{column: type}`` or ``[column, ...]``."""
    if value is None:
        return None
    if isinstance(value, list):
        out: dict[str, str] = {}
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"`schema` list entries must be non-empty column names, not {item!r}.")
            out[item.strip()] = "any"
        if not out:
            raise ValueError("`schema` cannot be empty.")
        return out
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if not isinstance(k, str) or not k.strip():
                raise ValueError(f"`schema` column names must be non-empty text, not {k!r}.")
            if not isinstance(v, str) or not v.strip():
                raise ValueError(f"`schema[{k!r}]` must be a non-empty type name, not {v!r}.")
            out[k.strip()] = v.strip()
        if not out:
            raise ValueError("`schema` cannot be empty.")
        return out
    raise ValueError("`schema` must be a dict of {column: type} or a list of column names.")


def _check_files(node: Node) -> None:
    """A folder of files: its output is the list of what people added to it
    (folders.py), so nothing else decides what that table holds. It is a push
    node in everything else: never run here, no upstream nodes, no schedule."""
    set_too = [
        name for name, on in (
            ("params", node.params), ("partition_by", node.partition_by), ("key", node.key), ("merge", node.merge),
            ("schema", node.schema), ("search", node.search), ("runs_on", node.runs_on),
        ) if on
    ]
    if set_too:
        raise ValueError(
            f"A folder of files (`files=True`) lists the files people add to it, so it can't have {', '.join(set_too)}. "
            "Put that on a node that reads the folder."
        )
    node.push = True


def _check_editable(node: Node, table: dict[str, Any]) -> None:
    """An editable table: its output is the rows people entered (tables.py).
    Like a folder of files it is a push node in everything else."""
    if "editable" not in table:
        raise ValueError(f"`{next(iter(table))}` is for an editable table: declare its columns with `editable={{...}}` too.")
    set_too = [
        name for name, on in (
            ("files", node.files), ("params", node.params), ("partition_by", node.partition_by), ("merge", node.merge),
            ("on_duplicate", node.on_duplicate != "error"), ("schema", node.schema), ("runs_on", node.runs_on),
        ) if on
    ]
    if set_too:
        raise ValueError(
            f"An editable table (`editable={{...}}`) holds the rows people enter, so it can't have {', '.join(set_too)}."
        )
    node.editable = tablespec.parse(table["editable"], node.key, table.get("rows_from"), table.get("apply", "auto"), table.get("agents", False))
    if node.editable["rows_from"] == node.name:
        raise ValueError("`rows_from` names another node: the one whose rows the table is about.")
    node.push = True


def _check_push(node: Node) -> None:
    """A push node's output comes from outside, so nothing here can make it:
    no upstream nodes to compute it from, no schedule to compute it on."""
    if node.deps:
        raise ValueError(
            "A push node takes no upstream nodes: its output is uploaded with `exuvia push`, not computed. "
            "Read it from another node instead."
        )
    if node.schedule:
        raise ValueError(
            "A push node has no schedule: its output arrives when it is pushed. "
            "Schedule the script that pushes it on the machine that has the data."
        )
    if node.live is not None:
        raise ValueError(
            "A push node can't be live: nothing here runs it, so opening a view can't refresh it."
        )


RUNS_ON = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def runs_on_label(value: Any) -> str | None:
    """``runs_on``: the label of the runners that run the node, such as
    ``"desk"``; None or empty: the project's executor."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not RUNS_ON.fullmatch(value.strip()):
        raise ValueError(
            f"`runs_on` names the label of the runners that run the node (`exuvia runner --label desk`): "
            f"letters, digits, `.`, `_` and `-`, up to 64 of them, not {value!r}."
        )
    return value.strip()


def _check_runs_on(node: Node) -> None:
    """A node run by a runner on someone's machine: not pushed, not live
    (opening a view must not wait on a desktop). Its upstream nodes are
    checked once the graph is known (``Project.graph``)."""
    if not node.runs_on:
        return
    if node.push:
        raise ValueError("A push node can't have `runs_on`: its output is uploaded, nothing runs it.")
    if node.live is not None:
        raise ValueError("A `runs_on` node can't be live: opening a view would wait on someone's desktop.")


def _runs_on_deps_error(node: Node, nodes: dict[str, Node]) -> str | None:
    """Why a runs_on node can't read its upstream nodes, as far as their code
    says: a runner is sent small JSON outputs, never tables. What a Python
    upstream returns is only known once it has run (runners.pack_inputs)."""
    if node.kind == "sql":
        return (
            "A `runs_on` SQL node takes no upstream nodes: SQL reads tables, and only small JSON outputs are "
            "sent to a runner. Join its output with other nodes downstream."
        )
    tables = [d for d in node.deps if nodes[d].kind == "sql" or nodes[d].partition_by or nodes[d].schema]
    if tables:
        return (
            f"A `runs_on` node reads only small JSON outputs of other nodes, and {', '.join(tables)} "
            f"{'is a table' if len(tables) == 1 else 'are tables'}: tables are not sent to a runner. "
            "Read them from a node downstream, or put what the runner needs in a node that returns JSON."
        )
    return None


MAX_LIVE_SECONDS = 7 * 24 * 3600


def _partition_column(value: Any) -> str | None:
    """``partition_by``: the name of one column of the node's output table."""
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or "\0" in value:
        raise ValueError(f"`partition_by` names one column of the output table, e.g. \"date\", not {value!r}.")
    return value.strip()


def _live_value(value: Any) -> float | None:
    """``live``: True (re-run every time a view that depends on the node is
    opened), False, or a number of seconds an output stays recent enough
    not to re-run. ``value`` is a Python literal or, from a SQL header, its text."""
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "yes", "on"):
            value = True
        elif text in ("false", "no", "off", ""):
            value = False
        else:
            try:
                value = float(text)
            except ValueError:
                value = None
    if value is True:
        return 0.0
    if value is False:
        return None
    if isinstance(value, (int, float)) and 0 <= value <= MAX_LIVE_SECONDS:
        return float(value)
    raise ValueError(
        f"`live` must be True, False or a number of seconds from 0 to {MAX_LIVE_SECONDS} "
        f"(how old an output may be before opening a view re-runs the node), not {value!r}."
    )


def _imported_modules(tree: ast.AST, package: str | None) -> set[str]:
    """Absolute module names a module's import statements may load, anywhere
    in it (imports inside functions too). ``package`` resolves relative imports;
    None skips them (node files are not part of a package)."""
    out: set[str] = set()
    for item in ast.walk(tree):
        if isinstance(item, ast.Import):
            out.update(alias.name for alias in item.names)
        elif isinstance(item, ast.ImportFrom):
            if item.level:
                base = package.split(".") if package else []
                if item.level > len(base):
                    continue
                prefix = ".".join(base[: len(base) - item.level + 1])
                module = f"{prefix}.{item.module}" if item.module else prefix
            else:
                module = item.module or ""
            if not module:
                continue
            out.add(module)
            # `from lib import stats` may name a submodule rather than an attribute.
            out.update(f"{module}.{alias.name}" for alias in item.names if alias.name != "*")
    return out


_SQL_HEADER = re.compile(r"^\s*--\s*([a-z_]+)\s*:\s*(.*?)\s*$")


def _comment_text(line: str) -> str:
    """A ``--`` comment line's text: the marker and the one space after it
    gone, any further indent (a nested list item's) kept."""
    text = line.strip()[2:]
    return (text[1:] if text.startswith(" ") else text).rstrip()


def _parse_sql(node: Node, text: str) -> None:
    desc: list[str] = []
    for line in text.splitlines():
        if not line.strip().startswith("--"):
            if line.strip():
                break
            continue
        setting = _sql_setting(line)
        if setting is None:
            desc.append(_comment_text(line))
            continue
        key, val = setting
        if key == "schedule":
            node.schedule = val or None
        elif key == "cascade":
            node.cascade = val.lower() not in {"false", "no", "0"}
        elif key == "chart":
            node.chart = json.loads(val)
        elif key == "tags":
            node.tags = [t.strip() for t in val.split(",") if t.strip()]
        elif key == "params":
            node.params = _param_names([t.strip() for t in val.split(",") if t.strip()])
        elif key in RUN_OPTIONS:
            _set_run_option(node, key, val)
        elif key == "live":
            node.live = _live_value(val)
        elif key == "partition_by":
            node.partition_by = _partition_column(val)
        elif key == "key":
            node.key = key_columns([t for t in val.split(",") if t.strip()])
        elif key == "on_duplicate":
            node.on_duplicate = on_duplicate_value(val.strip())
        elif key == "merge":
            node.merge = _merge_value(val)
        elif key == "publish":
            node.publish = destinations.check_target(val) if val.strip() else None
        elif key == "runs_on":
            node.runs_on = runs_on_label(val)
        elif key == "connection":
            if node.connection or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", val):
                raise ValueError("Give one hub connection name, e.g. -- connection: warehouse")
            node.connection = val
        elif key == "attach":
            alias, source = attach.check(val)
            if alias in node.attach:
                raise ValueError(f"`attach`: {alias} is attached twice; give each database its own name.")
            node.attach[alias] = source
        elif key == "store":
            mode = val.strip().lower()
            if mode not in ("parquet", "view"):
                raise ValueError(f"`store` must be 'parquet' or 'view', not {val!r}.")
            node.store = mode
        elif key == "search":
            from .search_index import normalize_search_config

            sval = val.strip()
            raw_search = json.loads(sval) if sval.startswith(("{", "[", '"')) else [t.strip() for t in sval.split(",") if t.strip()]
            node.search = normalize_search_config(raw_search)
    if node.connection and (node.attach or node.runs_on or node.params or node.store != "parquet"):
        raise ValueError("A hub connection reads one source query. Use attach, store, runs_on or params on a separate node.")
    if node.connection and (node.memory_mb or node.cpu_seconds):
        raise ValueError("The hub reads a connection's rows in batches: memory_mb and cpu_seconds are for nodes that compute. Use timeout here.")
    if node.store == "view" and (node.partition_by or node.key or node.merge or node.publish or node.runs_on or node.search):
        raise ValueError("`-- store: view` bypasses full storage and cannot be combined with partition_by, key, merge, publish, runs_on, or search.")
    # Markdown, as a Python node's docstring is: its lines and blank lines kept.
    node.description = "\n".join(desc).strip()
    _check_key(node)
    _check_runs_on(node)
    if node.schedule:
        _validate_cron(node.schedule)


_SQL_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)

_SQL_PARSE_LOCK = threading.Lock()
_SQL_PARSE_CON: tuple[int, Any] | None = None

_SUBQUERY_STARTERS = frozenset(
    {
        "select",
        "with",
        "from",
        "values",
        "pivot",
        "pivot_wider",
        "unpivot",
        "pivot_longer",
        "table",
        "describe",
        "summarize",
        "show",
    }
)
# Built-in SQL expressions whose syntax uses ``FROM`` for an expression argument,
# not a table clause (e.g. ``EXTRACT(year FROM col)``, ``TRIM(' ' FROM col)``).
_EXPR_FROM_FUNCS = frozenset({"extract", "trim", "substring", "substr", "overlay", "position"})
_CLAUSE_KEYWORDS = frozenset(
    {
        "select",
        "from",
        "where",
        "join",
        "inner",
        "left",
        "right",
        "full",
        "outer",
        "cross",
        "natural",
        "semi",
        "anti",
        "asof",
        "positional",
        "on",
        "using",
        "group",
        "having",
        "qualify",
        "window",
        "order",
        "limit",
        "offset",
        "fetch",
        "union",
        "intersect",
        "except",
        "set",
        "values",
        "into",
        "pivot",
        "pivot_wider",
        "unpivot",
        "pivot_longer",
        "tablesample",
        "with",
        "returning",
        "for",
        "in",
    }
)


def _sql_parse_con() -> Any:
    """Single-threaded in-memory DuckDB connection for SQL parsing (never touches disk)."""
    global _SQL_PARSE_CON
    pid = os.getpid()
    if _SQL_PARSE_CON is None or _SQL_PARSE_CON[0] != pid:
        import duckdb

        _SQL_PARSE_CON = (pid, duckdb.connect(":memory:", config={"threads": 1}))
    return _SQL_PARSE_CON[1]


def _query_table_strings(expr: Any) -> list[str]:
    """Literal table name string(s) in ``query_table('a')`` / ``query_table(['a', 'b'])``."""
    if not isinstance(expr, dict):
        return []
    if expr.get("type") == "VALUE_CONSTANT":
        lit = expr.get("literal")
        if isinstance(lit, dict) and lit.get("kind") == "STRING" and isinstance(lit.get("text"), str):
            return [lit["text"]]
    if expr.get("type") == "FUNCTION" and (expr.get("function_name") or "").lower() == "list_value":
        out: list[str] = []
        for arg in expr.get("arguments") or ():
            if isinstance(arg, dict):
                out.extend(_query_table_strings(arg.get("expression")))
        return out
    return []


def _record_query_table_name(
    raw: str,
    ctes: frozenset[str],
    record: Callable[[str, str, str, frozenset[str]], None],
) -> None:
    s = raw.strip()
    if not s:
        return
    if len(s) >= 2 and s[0] == s[-1] == '"':
        record("", "", s[1:-1].replace('""', '"'), ctes)
        return
    parts = [p.strip().strip('"').replace('""', '"') for p in s.split(".")]
    if len(parts) == 1:
        record("", "", parts[0], ctes)
    elif len(parts) == 2:
        record("", parts[0], parts[1], ctes)
    elif len(parts) >= 3:
        record(parts[0], parts[1], parts[2], ctes)


def _walk_cte_map(
    cte_map: Any,
    ctes: frozenset[str],
    record: Callable[[str, str, str, frozenset[str]], None],
) -> frozenset[str]:
    if not isinstance(cte_map, dict):
        return ctes
    entries = cte_map.get("map")
    if not isinstance(entries, list):
        return ctes
    cur = ctes
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        key = (entry.get("key") or "").lower()
        val = entry.get("value")
        if isinstance(val, dict):
            _walk_sql_ast(val.get("query_node"), cur, record)
        if key:
            cur = cur | {key}
    return cur


def _walk_sql_ast(
    node: Any,
    ctes: frozenset[str],
    record: Callable[[str, str, str, frozenset[str]], None],
) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_sql_ast(item, ctes, record)
        return
    if not isinstance(node, dict):
        return
    node_type = node.get("type")
    if node_type == "BASE_TABLE":
        record(
            node.get("catalog_name") or "",
            node.get("schema_name") or "",
            node.get("table_name") or "",
            ctes,
        )
        return
    if node_type == "SHOW_REF":
        if node.get("show_type") != "SHOW_SPECIAL" and node.get("table_name"):
            record(
                node.get("catalog_name") or "",
                node.get("schema_name") or "",
                node.get("table_name") or "",
                ctes,
            )
        if node.get("query") is not None:
            _walk_sql_ast(node["query"], ctes, record)
        return
    if node_type == "TABLE_FUNCTION":
        fn = node.get("function")
        if isinstance(fn, dict) and (fn.get("function_name") or "").lower() == "query_table":
            args = fn.get("arguments") or ()
            if args and isinstance(args[0], dict):
                for raw in _query_table_strings(args[0].get("expression")):
                    _record_query_table_name(raw, ctes, record)
        for v in node.values():
            _walk_sql_ast(v, ctes, record)
        return
    if node_type == "RECURSIVE_CTE_NODE":
        inner_ctes = _walk_cte_map(node.get("cte_map"), ctes, record)
        _walk_sql_ast(node.get("left"), inner_ctes, record)
        rec_name = (node.get("cte_name") or "").lower()
        rec_ctes = inner_ctes | ({rec_name} if rec_name else frozenset())
        _walk_sql_ast(node.get("right"), rec_ctes, record)
        for k, v in node.items():
            if k not in ("cte_map", "left", "right"):
                _walk_sql_ast(v, rec_ctes, record)
        return
    cte_map = node.get("cte_map")
    if isinstance(cte_map, dict) and cte_map.get("map"):
        inner_ctes = _walk_cte_map(cte_map, ctes, record)
        for k, v in node.items():
            if k != "cte_map":
                _walk_sql_ast(v, inner_ctes, record)
        return
    for v in node.values():
        _walk_sql_ast(v, ctes, record)


def _extract_select_ast(
    con: Any,
    query: str,
    outer_ctes: frozenset[str],
    record: Callable[[str, str, str, frozenset[str]], None],
) -> bool:
    """Parse ``query`` with DuckDB's JSON AST serializer; return False if non-SELECT or invalid."""
    try:
        raw_json = con.execute("SELECT json_serialize_sql(?)", [query]).fetchone()[0]
    except Exception:  # noqa: BLE001 - DuckDB parser/binder fallback
        return False
    parsed = json.loads(raw_json)
    if parsed.get("error"):
        return False
    _walk_sql_ast(parsed.get("statements"), outer_ctes, record)
    return True


def _code_tokens(sql: str) -> list[Any]:
    import duckdb

    from .sqltokens import tokenize

    try:
        return [t for t in tokenize(sql) if t.kind != duckdb.token_type.comment]
    except duckdb.Error:
        return []


def _matching_paren(tokens: list[Any], open_idx: int) -> int:
    depth = 0
    for i in range(open_idx, len(tokens)):
        if tokens[i].text == "(":
            depth += 1
        elif tokens[i].text == ")":
            depth -= 1
            if depth == 0:
                return i
    return len(tokens)


def _slice_inside_parens(sql: str, tokens: list[Any], open_idx: int, close_idx: int) -> str:
    start = tokens[open_idx].start + len(tokens[open_idx].text)
    end = tokens[close_idx].start if close_idx < len(tokens) else len(sql)
    return sql[start:end]


def _read_dotted_name(tokens: list[Any], i: int) -> tuple[list[str], int]:
    if i >= len(tokens) or tokens[i].name is None:
        return [], i
    parts = [tokens[i].name]
    i += 1
    while i + 1 < len(tokens) and tokens[i].text == "." and tokens[i + 1].name is not None:
        parts.append(tokens[i + 1].name)
        i += 2
    return parts, i


def _record_parts(
    parts: list[str],
    ctes: frozenset[str],
    record: Callable[[str, str, str, frozenset[str]], None],
) -> None:
    if len(parts) == 1:
        record("", "", parts[0], ctes)
    elif len(parts) == 2:
        record("", parts[0], parts[1], ctes)
    elif len(parts) >= 3:
        record(parts[0], parts[1], parts[2], ctes)


def _scan_subqueries_only(
    sql: str,
    tokens: list[Any],
    start: int,
    end: int,
    con: Any,
    ctes: frozenset[str],
    local_tables: set[str],
    record: Callable[[str, str, str, frozenset[str]], None],
) -> None:
    i = start
    while i < end:
        if tokens[i].text == "(":
            close = min(_matching_paren(tokens, i), end)
            first_kw = (tokens[i + 1].name or "").lower() if i + 1 < close else ""
            if first_kw in _SUBQUERY_STARTERS:
                sub = _slice_inside_parens(sql, tokens, i, close)
                if con is None or not _extract_select_ast(con, sub, ctes, record):
                    _scan_tokens_for_deps(sub, con, ctes, local_tables, record)
                i = close + 1
                continue
        i += 1


def _scan_tokens_for_deps(
    sql: str,
    con: Any,
    outer_ctes: frozenset[str],
    local_tables: set[str],
    record: Callable[[str, str, str, frozenset[str]], None],
) -> None:
    """Token-level relation extractor for non-SELECT statements (``PIVOT``,
    ``INSERT``, ``COPY``, etc.) and syntax-error fallback. Only reads table
    positions, never column aliases or column names."""
    tokens = _code_tokens(sql)
    if not tokens:
        return

    def eval_subquery(sub: str, cur_ctes: frozenset[str]) -> None:
        if con is not None and _extract_select_ast(con, sub, cur_ctes, record):
            return
        _scan_tokens_for_deps(sub, con, cur_ctes, local_tables, record)

    ctes = set(outer_ctes)
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.text == "(":
            prev_kw = (tokens[i - 1].name or "").lower() if i > 0 else ""
            close = _matching_paren(tokens, i)
            first_kw = (tokens[i + 1].name or "").lower() if i + 1 < close else ""
            if first_kw in _SUBQUERY_STARTERS:
                eval_subquery(_slice_inside_parens(sql, tokens, i, close), frozenset(ctes))
                i = close + 1
                continue
            if prev_kw in _EXPR_FROM_FUNCS:
                _scan_subqueries_only(sql, tokens, i + 1, close, con, frozenset(ctes), local_tables, record)
                i = close + 1
                continue
            i += 1
            continue

        kw = (tok.name or "").lower()
        if not kw:
            i += 1
            continue

        if kw in ("install", "load", "attach", "detach") and (i == 0 or tokens[i - 1].text == ";"):
            while i < n and tokens[i].text != ";":
                i += 1
            continue

        if kw == "with":
            j = i + 1
            recursive = False
            if j < n and (tokens[j].name or "").lower() == "recursive":
                recursive = True
                j += 1
            parsed_any = False
            while j < n and tokens[j].name is not None:
                cte_name = tokens[j].name.lower()
                k = j + 1
                if k < n and tokens[k].text == "(":
                    k = _matching_paren(tokens, k) + 1
                if k >= n or (tokens[k].name or "").lower() != "as":
                    break
                k += 1
                if k < n and (tokens[k].name or "").lower() == "not":
                    k += 1
                if k < n and (tokens[k].name or "").lower() == "materialized":
                    k += 1
                if k >= n or tokens[k].text != "(":
                    break
                close = _matching_paren(tokens, k)
                body_ctes = frozenset(ctes | ({cte_name} if recursive else set()))
                eval_subquery(_slice_inside_parens(sql, tokens, k, close), body_ctes)
                ctes.add(cte_name)
                parsed_any = True
                j = close + 1
                if j < n and tokens[j].text == ",":
                    j += 1
                    continue
                break
            i = j if parsed_any else i + 1
            continue

        if kw in ("from", "join"):
            is_from = kw == "from"
            i += 1
            while i < n:
                if (tokens[i].name or "").lower() == "lateral":
                    i += 1
                    if i >= n:
                        break
                if tokens[i].text == "(":
                    close = _matching_paren(tokens, i)
                    eval_subquery(_slice_inside_parens(sql, tokens, i, close), frozenset(ctes))
                    i = close + 1
                else:
                    parts, next_i = _read_dotted_name(tokens, i)
                    if not parts:
                        break
                    if next_i < n and tokens[next_i].text == "(":
                        close = _matching_paren(tokens, next_i)
                        if len(parts) == 1 and parts[0].lower() == "query_table":
                            import duckdb

                            for tk in tokens[next_i + 1 : close]:
                                if tk.kind == duckdb.token_type.string_const and len(tk.text) >= 2:
                                    _record_query_table_name(
                                        tk.text[1:-1].replace("''", "'"), frozenset(ctes), record
                                    )
                        _scan_subqueries_only(
                            sql, tokens, next_i + 1, close, con, frozenset(ctes), local_tables, record
                        )
                        i = close + 1
                    else:
                        _record_parts(parts, frozenset(ctes), record)
                        i = next_i
                # Optional table alias ([AS] alias [(col_aliases)])
                if i < n and (tokens[i].name or "").lower() == "as":
                    i += 1
                    if i < n and tokens[i].name is not None:
                        i += 1
                elif i < n and tokens[i].name is not None and tokens[i].name.lower() not in _CLAUSE_KEYWORDS:
                    i += 1
                if i < n and tokens[i].text == "(":
                    # Only skip column alias list, not a subquery
                    first_inner = (tokens[i + 1].name or "").lower() if i + 1 < n else ""
                    if first_inner not in _SUBQUERY_STARTERS:
                        i = _matching_paren(tokens, i) + 1
                if is_from and i < n and tokens[i].text == ",":
                    i += 1
                    continue
                break
            continue

        if kw in ("pivot", "pivot_wider", "unpivot", "pivot_longer"):
            i += 1
            if i < n and tokens[i].text == "(":
                close = _matching_paren(tokens, i)
                first_kw = (tokens[i + 1].name or "").lower() if i + 1 < close else ""
                if first_kw in _SUBQUERY_STARTERS:
                    eval_subquery(_slice_inside_parens(sql, tokens, i, close), frozenset(ctes))
                i = close + 1
            else:
                parts, next_i = _read_dotted_name(tokens, i)
                if parts and not (next_i < n and tokens[next_i].text == "("):
                    _record_parts(parts, frozenset(ctes), record)
                    i = next_i
            continue

        if kw in ("describe", "summarize", "show", "table", "copy"):
            i += 1
            if i < n and tokens[i].text == "(":
                close = _matching_paren(tokens, i)
                eval_subquery(_slice_inside_parens(sql, tokens, i, close), frozenset(ctes))
                i = close + 1
            else:
                next_kw = (tokens[i].name or "").lower() if i < n else ""
                if next_kw not in _SUBQUERY_STARTERS and not (kw == "show" and next_kw in ("tables", "all", "databases")):
                    parts, next_i = _read_dotted_name(tokens, i)
                    if parts and not (next_i < n and tokens[next_i].text == "("):
                        _record_parts(parts, frozenset(ctes), record)
                        i = next_i
            continue

        i += 1


def _extract_create_deps(
    sql: str,
    con: Any,
    local_tables: set[str],
    record: Callable[[str, str, str, frozenset[str]], None],
) -> None:
    tokens = _code_tokens(sql)
    if not tokens or (tokens[0].name or "").lower() != "create":
        _scan_tokens_for_deps(sql, con, frozenset(), local_tables, record)
        return
    i = 1
    n = len(tokens)
    if i + 1 < n and (tokens[i].name or "").lower() == "or" and (tokens[i + 1].name or "").lower() == "replace":
        i += 2
    while i < n and (tokens[i].name or "").lower() in ("temp", "temporary", "persistent"):
        i += 1
    if i >= n:
        return
    kind = (tokens[i].name or "").lower()
    if kind == "secret":
        return
    if kind in ("table", "view"):
        i += 1
        if (
            i + 2 < n
            and (tokens[i].name or "").lower() == "if"
            and (tokens[i + 1].name or "").lower() == "not"
            and (tokens[i + 2].name or "").lower() == "exists"
        ):
            i += 3
        parts, i = _read_dotted_name(tokens, i)
        local_name = parts[-1].lower() if parts else ""
        # Find top-level AS <query>
        depth = 0
        as_idx = -1
        for j in range(i, n):
            if tokens[j].text == "(":
                depth += 1
            elif tokens[j].text == ")":
                depth = max(0, depth - 1)
            elif depth == 0 and (tokens[j].name or "").lower() == "as":
                as_idx = j
                break
        if as_idx >= 0 and as_idx + 1 < n:
            sub = sql[tokens[as_idx + 1].start :]
            if not _extract_select_ast(con, sub, frozenset(), record):
                _scan_tokens_for_deps(sub, con, frozenset(), local_tables, record)
        if local_name:
            local_tables.add(local_name)
        return
    if kind in ("macro", "function"):
        depth = 0
        as_idx = -1
        for j in range(i + 1, n):
            if tokens[j].text == "(":
                depth += 1
            elif tokens[j].text == ")":
                depth = max(0, depth - 1)
            elif depth == 0 and (tokens[j].name or "").lower() == "as":
                as_idx = j
                break
        if as_idx >= 0 and as_idx + 1 < n:
            if (tokens[as_idx + 1].name or "").lower() == "table" and as_idx + 2 < n:
                sub = sql[tokens[as_idx + 2].start :]
                if not _extract_select_ast(con, sub, frozenset(), record):
                    _scan_tokens_for_deps(sub, con, frozenset(), local_tables, record)
            else:
                expr_sql = sql[tokens[as_idx + 1].start :].rstrip().rstrip(";")
                if not _extract_select_ast(con, f"SELECT {expr_sql}", frozenset(), record):
                    _scan_tokens_for_deps(expr_sql, con, frozenset(), local_tables, record)
        return
    _scan_tokens_for_deps(sql, con, frozenset(), local_tables, record)


def _extract_set_deps(
    sql: str,
    con: Any,
    local_tables: set[str],
    record: Callable[[str, str, str, frozenset[str]], None],
) -> None:
    tokens = _code_tokens(sql)
    if len(tokens) < 4 or (tokens[0].name or "").lower() != "set" or (tokens[1].name or "").lower() != "variable":
        return
    depth = 0
    for j in range(2, len(tokens)):
        if tokens[j].text == "(":
            depth += 1
        elif tokens[j].text == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and (tokens[j].text == "=" or (tokens[j].name or "").lower() == "to"):
            if j + 1 < len(tokens):
                expr_sql = sql[tokens[j + 1].start :].rstrip().rstrip(";")
                if not _extract_select_ast(con, f"SELECT {expr_sql}", frozenset(), record):
                    _scan_tokens_for_deps(expr_sql, con, frozenset(), local_tables, record)
            return


def sql_deps(text: str, names: set[str], attached: set[str] | None = None) -> list[str]:
    """The nodes a SQL node reads: only tables/relations the query reads, never
    column aliases, column names, CTEs, or tables of an attached database
    (``crm.public.orders``, by the header's ``attach`` or an ``ATTACH ... AS crm``
    statement)."""
    if not names:
        return []
    low = text.lower()
    if not any(n.lower() in low for n in names):
        return []

    import duckdb

    aliases = {a.lower() for a in attached or ()}
    local_tables: set[str] = set()
    found: list[str] = []

    def add_table(tbl: str, *, skip: frozenset[str] | set[str]) -> None:
        if tbl in skip:
            return
        cand = tbl
        if cand not in names and "." in cand:  # "<node>.<part>", one quoted name
            cand = cand.split(".", 1)[0]
        if cand in names and cand not in found:
            found.append(cand)

    def record(catalog: str, schema: str, table: str, ctes: frozenset[str]) -> None:
        cat = catalog.lower()
        sch = schema.lower()
        tbl = table.lower()
        if not tbl:
            return
        if cat:
            if cat in aliases:
                return
            if cat in ("memory", "temp"):
                if sch in ("", "main"):
                    add_table(tbl, skip=local_tables)
                elif sch in names and sch not in found:
                    found.append(sch)
            return
        if sch:
            if sch in aliases:
                return
            if sch in ("main", "temp"):
                add_table(tbl, skip=local_tables)
            elif sch in names and sch not in found:
                found.append(sch)
            return
        add_table(tbl, skip=ctes | local_tables)

    st = duckdb.StatementType
    skip_types = (st.LOAD, st.PRAGMA, st.DETACH, st.DROP)
    with _SQL_PARSE_LOCK:
        con = _sql_parse_con()
        try:
            stmts = con.extract_statements(text)
        except duckdb.Error:
            aliases |= attach.aliases_in_sql(_SQL_COMMENT.sub(" ", text))
            _scan_tokens_for_deps(text, con, frozenset(), local_tables, record)
            return found

        for stmt in stmts:
            q = stmt.query
            if stmt.type == st.ATTACH:
                aliases |= attach.aliases_in_sql(_SQL_COMMENT.sub(" ", q))
            elif stmt.type in skip_types:
                continue
            elif stmt.type == st.SELECT:
                if not _extract_select_ast(con, q, frozenset(), record):
                    _scan_tokens_for_deps(q, con, frozenset(), local_tables, record)
            elif stmt.type == st.CREATE:
                _extract_create_deps(q, con, local_tables, record)
            elif stmt.type == st.SET:
                _extract_set_deps(q, con, local_tables, record)
            else:
                _scan_tokens_for_deps(q, con, frozenset(), local_tables, record)

    return found


def is_asset(rel: str) -> bool:
    """Whether ``rel`` is a view's asset (VIEW_ASSETS): bytes, not text."""
    return PurePosixPath(rel).suffix in VIEW_ASSETS


def _mb(n: int) -> str:
    return f"{n / (1024 * 1024):.1f}".removesuffix(".0") + " MB"


def _asset_too_big(rel: str, size: int) -> str:
    return (
        f"{rel} is {_mb(size)}: a view's picture, font, sound or model is at most {_mb(VIEW_ASSET_MAX_BYTES)}. "
        "Make it smaller (a .webp or .avif picture at the size it is shown)."
    )


def _assets_too_big(size: int) -> str:
    return f"the view's pictures, fonts, sounds and models are {_mb(size)} together, and a view has at most {_mb(VIEW_ASSETS_MAX_BYTES)}."


def asset_text(rel: str, data: bytes) -> str:
    """An asset as text: its data: URL, of the media type its name says."""
    return f"data:{VIEW_ASSETS[PurePosixPath(rel).suffix]};base64,{base64.b64encode(data).decode('ascii')}"


def asset_bytes(rel: str, text: str) -> bytes:
    """The bytes of asset ``rel`` from its data: URL. ValueError for any other text."""
    head, comma, body = text.partition(",") if isinstance(text, str) else ("", "", "")
    if head.startswith("data:") and head.endswith(";base64") and comma:
        try:
            return base64.b64decode("".join(body.split()), validate=True)
        except ValueError:
            pass
    raise ValueError(
        f"{rel} is not text: give its bytes as a data: URL (data:{VIEW_ASSETS[PurePosixPath(rel).suffix]};base64,...)"
    )


def asset_note(rel: str, text: str) -> str:
    """An asset in a line for a reader of text (a model): what it is and its size, not its bytes."""
    size = len(asset_bytes(rel, text))
    return f"({VIEW_ASSETS[PurePosixPath(rel).suffix]}, {size / 1024:.1f} KB: not text, not shown)"


def code_text(path: Path, rel: str) -> str:
    """One of the project's code files as the text its saved versions hold:
    a view's asset (``rel`` under ``views/``, or in a view's folder) is its
    data: URL. ValueError for a file that is not text, and for an asset too
    big to keep."""
    if not is_asset(rel):
        return path.read_text(encoding="utf-8")
    size = path.stat().st_size
    if size > VIEW_ASSET_MAX_BYTES:
        raise ValueError(_asset_too_big(rel, size))
    return asset_text(rel, path.read_bytes())


def code_bytes(rel: str, text: str) -> bytes:
    """The bytes of a saved version of code file ``rel``: what code_text read."""
    return asset_bytes(rel, text) if is_asset(rel) else text.encode("utf-8")


def _view_parts(rel: str) -> list[str]:
    """The parts of a view file path; ValueError unless it is a plain relative
    path with an allowed extension."""
    parts = rel.split("/") if isinstance(rel, str) else []
    if not parts or len(parts) > 8 or not all(_VIEW_PART.match(p) and p not in _VIEW_SKIP for p in parts):
        raise ValueError(
            "view file paths are relative to the view folder, e.g. App.tsx or components/Chart.tsx "
            "(letters, digits, `_`, `-` and `.`; no `..`, no leading `/`)"
        )
    if not parts[-1].endswith(VIEW_SUFFIXES):
        raise ValueError(f"view files are {', '.join(VIEW_SUFFIXES)}")
    return parts


def doc_path(ref: Any) -> str:
    """The project-relative path a document reference names: ``README.md``
    (also ``README``, any case), or a Markdown file under ``docs/``, written
    in full (``docs/plan.md``) or short (``plan``, ``plan.md``,
    ``docs/plan``, ``research/notes``). ValueError for anything else."""
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("a document is README.md or a Markdown file under docs/, e.g. docs/plan.md")
    ref = ref.strip()
    if ref.lower() in ("readme", "readme.md"):
        return README
    parts = ref.split("/")
    if parts[0] == DOC_DIR:
        parts = parts[1:]
    if parts and "." not in parts[-1]:
        parts[-1] += ".md"  # `plan` is docs/plan.md
    if not parts or len(parts) > 6 or not all(_DOC_PART.match(p) for p in parts) or not parts[-1].endswith(".md"):
        raise ValueError(
            "documents are README.md or Markdown files under docs/, e.g. docs/plan.md or docs/research/notes.md "
            "(letters, digits, `_`, `-` and `.`; ending in .md)"
        )
    return "/".join([DOC_DIR, *parts])


def doc_name(path: str) -> str:
    """The short name of a document, as `[[doc:…]]` writes it: ``README``, ``plan``, ``research/notes``."""
    if path == README:
        return "README"
    return path.removeprefix(f"{DOC_DIR}/").removesuffix(".md")


def doc_title(text: str, path: str) -> str:
    """A document's first ``#`` heading, else its short name."""
    fence = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith(("```", "~~~")):
            fence = not fence
        elif not fence and s.startswith("# "):
            return s[2:].strip().strip("#").strip() or doc_name(path)
    return doc_name(path)


def doc_summary(text: str, limit: int = 280) -> str:
    """The first paragraph of prose in a Markdown document, as plain text: no
    headings, code, HTML, images, tables or front matter, links reduced to
    their words. What the hub shows under a project's name from its README."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":  # YAML front matter
        end = next((i for i, ln in enumerate(lines[1:], 1) if ln.strip() in ("---", "...")), None)
        lines = lines[end + 1 :] if end else lines
    para: list[str] = []
    fence = comment = False
    for line in lines:
        s = line.strip()
        if s.startswith(("```", "~~~")):
            fence = not fence
            if para:
                break
            continue
        if fence:
            continue
        if comment or s.startswith("<!--"):
            comment = "-->" not in s
            continue
        skip = (
            not s
            or s.startswith(("#", "<", "|", ">", "---", "***", "==="))
            or re.fullmatch(r"(\[?!\[[^\]]*\]\([^)]*\)\]?(\([^)]*\))?\s*)+", s)  # a row of badges
        )
        if skip:
            if para:
                break
            continue
        para.append(s)
    out = " ".join(para)
    out = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", out)
    out = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", out)
    out = DOC_LINK.sub(lambda m: (m.group(3) or m.group(2)).strip(), out)
    out = re.sub(r"(\*\*|__|`)", "", out)
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > limit:
        out = out[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return out


def doc_links(text: str) -> list[dict[str, str]]:
    """Every `[[kind:target]]` link in a document, once each, in order."""
    seen: set[tuple[str, str]] = set()
    out = []
    for m in DOC_LINK.finditer(text):
        key = (m.group(1), m.group(2).strip())
        if key not in seen:
            seen.add(key)
            out.append({"kind": key[0], "target": key[1]})
    return out


def _view_file(base: Path, rel: str) -> Path:
    path = base.joinpath(*_view_parts(rel))
    if not path.resolve().is_relative_to(base):
        raise ValueError(f"{rel} resolves outside {base.parent.name}/{base.name}/")
    return path


def check_view_manifest(raw: Any) -> tuple[dict[str, Any], list[str]]:
    """A view manifest with defaults filled in, and what is wrong with it.
    Malformed fields fall back to their defaults so a broken view can still
    be listed. ``title`` is empty when not given (the view name stands in)."""
    clean: dict[str, Any] = {
        "title": "",
        "description": "",
        "runtime": VIEW_RUNTIMES[0],
        "entry": VIEW_DEFAULT_ENTRY,
        "reads": [],
        "edits": [],
        "docs": [],
        "actions": [],
        "canvas": None,
        "card": None,
        "publish": None,
    }
    if not isinstance(raw, dict):
        return clean, [f"{VIEW_MANIFEST} must be a JSON object."]
    problems: list[str] = []
    unknown = sorted(str(k) for k in raw if k not in VIEW_MANIFEST_KEYS)
    if unknown:
        problems.append(f"Unknown key(s) in {VIEW_MANIFEST}: {', '.join(unknown)} (allowed: {', '.join(VIEW_MANIFEST_KEYS)}).")
    for key in ("title", "description"):
        value = raw.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            clean[key] = value.strip()
        else:
            problems.append(f"`{key}` must be a string.")
    runtime = raw.get("runtime")
    if runtime is not None:
        if runtime in VIEW_RUNTIMES:
            clean["runtime"] = runtime
        else:
            problems.append(f"Unknown runtime {runtime!r}; available: {', '.join(VIEW_RUNTIMES)}.")
    entry = raw.get("entry")
    if entry is not None:
        try:
            if not isinstance(entry, str) or not entry.endswith(VIEW_ENTRY_SUFFIXES):
                raise ValueError
            _view_parts(entry)
            clean["entry"] = entry
        except ValueError:
            problems.append(
                f"`entry` must be a file path in the view ending in {', '.join(VIEW_ENTRY_SUFFIXES)}, e.g. App.tsx."
            )
    reads = raw.get("reads")
    if reads is not None:
        if isinstance(reads, list) and all(isinstance(r, str) and NODE_NAME.match(r) for r in reads):
            clean["reads"] = list(dict.fromkeys(reads))
        else:
            problems.append('`reads` must be a list of node names, e.g. ["prices", "rolling_vol"].')
    edits = raw.get("edits")
    if edits is not None:
        if isinstance(edits, list) and all(isinstance(e, str) and NODE_NAME.match(e) for e in edits):
            clean["edits"] = list(dict.fromkeys(edits))
        else:
            problems.append('`edits` must be a list of editable tables, e.g. ["theme_notes"].')
    docs = raw.get("docs")
    if docs is not None:
        try:
            if not isinstance(docs, list):
                raise ValueError
            # By short name, however the manifest wrote it: `docs/plan.md` is `plan`.
            clean["docs"] = list(dict.fromkeys(doc_name(doc_path(d)) for d in docs))
        except ValueError:
            problems.append(
                '`docs` must be a list of project documents, e.g. ["README", "backtest", "research/notes"].'
            )
    actions = raw.get("actions")
    if actions is not None:
        if isinstance(actions, list) and all(is_view_action(a) for a in actions):
            clean["actions"] = list(dict.fromkeys(actions))
        else:
            problems.append(
                f"`actions` must be a list of {', '.join(VIEW_ACTIONS)}, or \"action:<name>\" for a declared project action."
            )
    canvas = raw.get("canvas")
    if canvas is not None:
        try:
            clean["canvas"] = view_canvas(canvas)
        except ValueError as e:
            problems.append(str(e))
    card = raw.get("card")
    if card is not None:
        try:
            if not isinstance(card, str) or not card.endswith(VIEW_CARD_SUFFIXES):
                raise ValueError
            _view_parts(card)
            clean["card"] = card
        except ValueError:
            problems.append(
                f"`card` must be the path of a picture in the view ending in {', '.join(VIEW_CARD_SUFFIXES)}, e.g. card.png."
            )
    pub = raw.get("publish")
    if pub is not None:
        if isinstance(pub, dict) and isinstance(pub.get("out"), str) and pub["out"].strip():
            clean["publish"] = dict(pub)
        else:
            problems.append('`publish` must be an object with a non-empty `out` directory path.')
    return clean, problems


def view_canvas(value: Any) -> dict[str, int] | None:
    """A view's ``canvas`` setting: false (not pinned), true (pinned at the
    default size) or ``{"width", "height"}`` in pixels."""
    if value is False or value is None:
        return None
    if value is True:
        return dict(VIEW_CANVAS_DEFAULT)
    if isinstance(value, dict) and not set(value) - set(VIEW_CANVAS_DEFAULT):
        out = dict(VIEW_CANVAS_DEFAULT)
        for key, (lo, hi) in VIEW_CANVAS_LIMITS.items():
            if key not in value:
                continue
            n = value[key]
            if isinstance(n, bool) or not isinstance(n, (int, float)) or not lo <= n <= hi:
                raise ValueError(f"`canvas.{key}` must be a number of pixels from {lo} to {hi}, not {n!r}.")
            out[key] = int(n)
        return out
    raise ValueError(
        '`canvas` pins the view on the canvas: true, false, or {"width": 560, "height": 360} in pixels.'
    )


STAGE_TITLE_MAX = 64
STAGE_DESCRIPTION_MAX = 500


def check_stage(name: Any, spec: Any) -> tuple[dict[str, Any], str | None]:
    """One entry of ``exuvia.json`` ``stages`` with defaults filled in, and
    what is wrong with it. ``spec`` is ``{"title", "description", "nodes"}``,
    or the list of nodes alone."""
    clean: dict[str, Any] = {"title": "", "description": "", "nodes": []}
    if not isinstance(name, str) or not NODE_NAME.match(name):
        return clean, "Stage names are snake_case identifiers, like node names (e.g. ingest)."
    if isinstance(spec, list):
        spec = {"nodes": spec}
    if not isinstance(spec, dict):
        return clean, 'A stage is {"title", "description", "nodes"} or a list of node names.'
    unknown = sorted(str(k) for k in spec if k not in clean)
    if unknown:
        return clean, f"Unknown key(s) in stage {name}: {', '.join(unknown)} (allowed: title, description, nodes)."
    for key, limit in (("title", STAGE_TITLE_MAX), ("description", STAGE_DESCRIPTION_MAX)):
        value = spec.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or len(value) > limit:
            return clean, f"`{key}` of stage {name} must be text of at most {limit} characters."
        clean[key] = value.strip()
    nodes = spec.get("nodes")
    if nodes is not None:
        if not isinstance(nodes, list) or not all(isinstance(n, str) and NODE_NAME.match(n) for n in nodes):
            return clean, f'`nodes` of stage {name} must be a list of node names, e.g. ["prices", "returns"].'
        clean["nodes"] = list(dict.fromkeys(nodes))
    return clean, None


RUN_OPTIONS = ("retries", "retry_delay", "overlap", "timeout", "memory_mb", "cpu_seconds")
# Header settings a SQL node's leading `--` lines can make, and the ones of
# them an empty value leaves out (that line is then description).
_SQL_SETTINGS = {"schedule", "cascade", "params", "live", "partition_by", "key", "merge", "connection"}
_SQL_SETTINGS_WITH_VALUE = {"chart", "tags", "on_duplicate", "runs_on", "attach", "publish", "store", "search", *RUN_OPTIONS}
MAX_RETRIES = 10
MAX_TIMEOUT = 86400
# The run options that are a number with a range, or None for the server's own.
# memory_mb starts at twice what a runner needs before the node has done anything.
RUN_LIMITS = {
    "timeout": ("seconds", 1, MAX_TIMEOUT),
    "memory_mb": ("MB", 128, 16 * 1024 * 1024),
    "cpu_seconds": ("seconds of CPU time", 1, 100 * 86400),
}
OVERLAP_POLICIES = ("queue", "skip")


def _set_run_option(node: Node, key: str, value: Any) -> None:
    """Validate one of a node's run options (``retries``, ``retry_delay``,
    ``overlap``, and RUN_LIMITS) and set it. ``value`` is a Python literal or, from a SQL
    header, its text."""
    if key == "retries":
        try:
            n = int(str(value).strip()) if not isinstance(value, bool) else -1
        except ValueError:
            n = -1
        if not 0 <= n <= MAX_RETRIES:
            raise ValueError(f"`retries` must be a whole number from 0 to {MAX_RETRIES}, not {value!r}.")
        node.retries = n
    elif key == "retry_delay":
        try:
            secs = float(str(value).strip()) if not isinstance(value, bool) else -1.0
        except ValueError:
            secs = -1.0
        if not 0 <= secs <= 3600:
            raise ValueError(f"`retry_delay` must be a number of seconds from 0 to 3600, not {value!r}.")
        node.retry_delay = secs
    elif key == "overlap":
        policy = str(value).strip().lower()
        if policy not in OVERLAP_POLICIES:
            raise ValueError(f'`overlap` must be "queue" or "skip", not {value!r}.')
        node.overlap = policy
    elif key in RUN_LIMITS:
        unit, least, most = RUN_LIMITS[key]
        if value is None or str(value).strip().lower() == "none":
            setattr(node, key, None)
            return
        try:
            number = float(str(value).strip()) if not isinstance(value, bool) else 0.0
        except ValueError:
            number = 0.0
        if not least <= number <= most:
            raise ValueError(f"`{key}` must be a number of {unit} from {least} to {most}, not {value!r}.")
        setattr(node, key, number)


def _validate_cron(expr: str) -> None:
    from croniter import croniter

    if not croniter.is_valid(expr):
        raise ValueError(f"Invalid cron schedule: {expr!r}")


def _param_names(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) and NODE_NAME.match(v) for v in value):
        raise ValueError('`params` must be a list of parameter names, e.g. params=["as_of"].')
    return list(dict.fromkeys(value))


def coerce_param(name: str, ptype: str, value: Any, today: Callable[[], str]) -> Any:
    """Validate one parameter value and normalize it to its JSON form."""
    if value is None:
        return None
    try:
        if ptype == "date":
            if isinstance(value, str) and value.strip().lower() == "today":
                return today()
            if isinstance(value, datetime):
                return value.date().isoformat()
            if isinstance(value, date):
                return value.isoformat()
            return date.fromisoformat(str(value).strip()).isoformat()
        if ptype == "number":
            if isinstance(value, bool):
                raise ValueError("not a number")
            num = float(value)
            return int(num) if num.is_integer() else num
        if ptype == "boolean":
            if isinstance(value, bool):
                return value
            text = str(value).strip().lower()
            if text in {"true", "1", "yes"}:
                return True
            if text in {"false", "0", "no"}:
                return False
            raise ValueError("not a boolean")
        return str(value)
    except (TypeError, ValueError) as e:
        raise ValueError(f"parameter `{name}` expects a {ptype}, got {value!r}") from e


def _is_action_decorator(dec: ast.expr) -> ast.Call | bool:
    target = dec.func if isinstance(dec, ast.Call) else dec
    is_action = (isinstance(target, ast.Attribute) and target.attr == "action") or (
        isinstance(target, ast.Name) and target.id == "action"
    )
    if not is_action:
        return False
    return dec if isinstance(dec, ast.Call) else True


def _annotation_type(ann: ast.expr | None) -> str:
    """Map a Python type annotation AST to a JSON-friendly ActionParam type."""
    if ann is None:
        return "any"
    # Unwrap `T | None` / `Optional[T]`
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        parts = [p for p in (ann.left, ann.right) if not (isinstance(p, ast.Constant) and p.value is None)]
        if len(parts) == 1:
            return _annotation_type(parts[0])
        return "any"
    if isinstance(ann, ast.Subscript):
        base = ann.value.id if isinstance(ann.value, ast.Name) else (
            ann.value.attr if isinstance(ann.value, ast.Attribute) else ""
        )
        if base == "Optional":
            return _annotation_type(ann.slice)
        if base in ("dict", "Dict", "Mapping"):
            return "object"
        if base in ("list", "List", "Sequence", "tuple", "Tuple"):
            return "array"
        return "any"
    if isinstance(ann, ast.Name):
        return {
            "str": "string",
            "int": "integer",
            "float": "number",
            "bool": "boolean",
            "dict": "object",
            "list": "array",
        }.get(ann.id, "any")
    return "any"


def parse_action(path: Path, root: Path) -> Action:
    """Read one ``actions/<name>.py`` file statically via AST."""
    act = Action(name=path.stem, path=path.relative_to(root).as_posix())
    if not NODE_NAME.match(act.name):
        act.parse_error = "Action file name must be a snake_case identifier."
        return act
    try:
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text.replace("\r\n", "\n").replace("\r", "\n"))
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as e:
        act.parse_error = f"Could not parse action: {e}"
        return act
    fn: ast.FunctionDef | None = None
    call: ast.Call | bool = False
    for item in tree.body:
        if isinstance(item, ast.FunctionDef):
            for dec in item.decorator_list:
                found = _is_action_decorator(dec)
                if found:
                    fn, call = item, found
                    break
        if fn:
            break
    if fn is None:
        act.parse_error = "No function decorated with @exuvia.action found."
        return act
    act.line = fn.lineno
    act.description = (ast.get_docstring(fn) or ast.get_docstring(tree) or "").strip()
    if fn.args.vararg is not None or fn.args.kwarg is not None:
        act.parse_error = "@exuvia.action functions must declare explicit parameters (no *args or **kwargs)."
        return act
    pos_args = list(fn.args.posonlyargs) + list(fn.args.args)
    pos_defaults = [None] * (len(pos_args) - len(fn.args.defaults)) + list(fn.args.defaults)
    params: list[ActionParam] = []
    for arg, default_node in list(zip(pos_args, pos_defaults, strict=True)) + list(
        zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True)
    ):
        has_default = default_node is not None
        default_val: Any = None
        if has_default:
            try:
                default_val = ast.literal_eval(default_node)
            except (ValueError, TypeError):
                act.parse_error = f"Default for parameter `{arg.arg}` must be a literal."
                return act
        params.append(
            ActionParam(
                name=arg.arg,
                type=_annotation_type(arg.annotation),
                required=not has_default,
                default=default_val,
            )
        )
    act.params = params
    if isinstance(call, ast.Call):
        for kw in call.keywords:
            if kw.arg is None:
                act.parse_error = "@exuvia.action arguments must be literal keyword arguments."
                return act
            try:
                val = ast.literal_eval(kw.value)
            except (ValueError, TypeError):
                act.parse_error = f"@exuvia.action({kw.arg}=...) must be a literal."
                return act
            if kw.arg == "confirm":
                if val is not None and (not isinstance(val, str) or len(val.strip()) > ACTION_CONFIRM_MAX):
                    act.parse_error = f"confirm must be a string of at most {ACTION_CONFIRM_MAX} characters."
                    return act
                act.confirm = val.strip() if isinstance(val, str) and val.strip() else None
            elif kw.arg == "human_only":
                if not isinstance(val, bool):
                    act.parse_error = "human_only must be a boolean."
                    return act
                act.human_only = val
            elif kw.arg == "refreshes":
                if val is not None:
                    if not isinstance(val, list) or not all(isinstance(r, str) and NODE_NAME.match(r) for r in val):
                        act.parse_error = "refreshes must be a list of node names."
                        return act
                    act.refreshes = list(dict.fromkeys(val))
            elif kw.arg == "timeout":
                if isinstance(val, bool) or not isinstance(val, (int, float)) or val < 1 or val > ACTION_TIMEOUT_MAX:
                    act.parse_error = f"timeout must be between 1 and {int(ACTION_TIMEOUT_MAX)} seconds."
                    return act
                act.timeout = float(val)
            else:
                act.parse_error = f"Unknown @exuvia.action option: {kw.arg!r}."
                return act
    return act


def coerce_action_args(action: Action, raw_args: Any) -> dict[str, Any]:
    """Validate and normalize ``raw_args`` against ``action.params``."""
    import math

    if raw_args is None:
        raw_args = {}
    if not isinstance(raw_args, dict):
        raise ValueError("Action arguments must be a JSON object.")
    by_name = {p.name: p for p in action.params}
    unknown = sorted(set(raw_args) - set(by_name))
    if unknown:
        raise ValueError(f"Unknown argument(s) for action `{action.name}`: {', '.join(unknown)}.")
    out: dict[str, Any] = {}
    for p in action.params:
        if p.name not in raw_args:
            if p.required:
                raise ValueError(f"Missing required argument `{p.name}` for action `{action.name}`.")
            out[p.name] = p.default
            continue
        val = raw_args[p.name]
        if val is None:
            if p.required and p.type != "any":
                raise ValueError(f"Argument `{p.name}` cannot be null.")
            out[p.name] = None
            continue
        if p.type == "string":
            if not isinstance(val, str):
                raise ValueError(f"Argument `{p.name}` expects a string.")
            out[p.name] = val
        elif p.type == "boolean":
            if not isinstance(val, bool):
                raise ValueError(f"Argument `{p.name}` expects a boolean.")
            out[p.name] = val
        elif p.type == "integer":
            if isinstance(val, bool) or not isinstance(val, int):
                raise ValueError(f"Argument `{p.name}` expects an integer.")
            out[p.name] = val
        elif p.type == "number":
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                raise ValueError(f"Argument `{p.name}` expects a finite number.")
            out[p.name] = float(val) if isinstance(val, float) else val
        elif p.type == "object":
            if not isinstance(val, dict):
                raise ValueError(f"Argument `{p.name}` expects an object.")
            out[p.name] = val
        elif p.type == "array":
            if not isinstance(val, list):
                raise ValueError(f"Argument `{p.name}` expects an array.")
            out[p.name] = val
        else:
            out[p.name] = val
    return out

