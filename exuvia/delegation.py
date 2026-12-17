"""Delegated schedule identity authorization (#576).

An ordinary cron schedule runs with no signed-in caller. When a scheduled node
needs to call an external service on behalf of a specific person (for example a
host-managed OAuth connection), a signed-in editor can explicitly authorize
that one scheduled node to run with their identity.

Approvals live in the project's record store (``schedule_authorizations`` in
``store.py``), never in editable project files, and are never carried by project
copies (``Hub.fork``) or project exports (``transfer.py``). They cover the
node's file, every ``lib/`` helper it imports, every upstream ancestor node and
its helpers, and the project's ``pyproject.toml``, ``uv.lock`` and
``exuvia.json`` — following the desktop runner's code approval model
(``runners.py`` / ``desktop.py``).

Delegated execution is evaluated live before every scheduled attempt: if the
approval was revoked, the authorizing user is disabled or loses edit access, or
any covered code or dependency changes, delegated identity is paused. The cron
still runs without an identity proof so any protected external-service call
fails cleanly rather than falling back to another account, and the schedule
status explains why and how to reauthorize.
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

from . import auth
from .project import Graph
from .runners import PROJECT_FILES, files_hash
from .sharing import at_least

_UNSET: Any = object()

REAUTHORIZE_HINT = (
    "Review the covered files and reauthorize this schedule in Settings → Schedule "
    "(or POST /api/nodes/{node}/schedule/authorization)."
)


def covered_files(root: Path, graph: Graph, node_name: str) -> dict[str, str]:
    """The files a schedule authorization for ``node_name`` covers: the node
    itself, its imported ``lib/`` helpers, every upstream ancestor node and its
    helpers, and the project's dependency/config files (``pyproject.toml``,
    ``uv.lock``, ``exuvia.json``). Paths are relative to ``root``."""
    node = graph.nodes.get(node_name)
    if node is None:
        return {}
    rels: list[str] = [node.path, *node.helpers]
    for anc_name in sorted(graph.ancestors(node_name)):
        anc = graph.nodes.get(anc_name)
        if anc is not None:
            rels.append(anc.path)
            rels.extend(anc.helpers)
    rels.extend(PROJECT_FILES)
    out: dict[str, str] = {}
    resolved_root = root.resolve()
    for rel in dict.fromkeys(rels):
        p = (root / rel).resolve()
        if not p.is_file() or not p.is_relative_to(resolved_root):
            continue
        out[rel] = p.read_text(encoding="utf-8")
    return out


def file_hashes(files: dict[str, str]) -> dict[str, str]:
    """Per-file SHA-256 digests (16 hex chars) for reporting which files changed."""
    return {rel: hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] for rel, text in sorted(files.items())}


def code_hash(files: dict[str, str]) -> str:
    """Combined digest of ``files`` (reuses ``runners.files_hash``)."""
    return files_hash(files)


def changed_files(approved: dict[str, str], current: dict[str, str]) -> list[str]:
    """Sorted paths added, removed or modified since ``approved`` was recorded."""
    return sorted(p for p in set(approved) | set(current) if approved.get(p) != current.get(p))


def default_visibility(*, identifies_people: bool) -> dict[str, Any]:
    """Who can see saved outputs on a single-project server (``exuvia serve``)."""
    if identifies_people:
        summary = "Anyone who can sign in to this server can view saved outputs."
        return {
            "shared": True,
            "general": "edit",
            "owner": None,
            "members": [],
            "active_links": 0,
            "group": None,
            "summary": summary,
            "warning": (
                "Saved outputs are shared across everyone who can sign in to this server. "
                "Data fetched with your identity will be visible to them."
            ),
        }
    return {
        "shared": False,
        "general": "private",
        "owner": None,
        "members": [],
        "active_links": 0,
        "group": None,
        "summary": "Only people with access to this server can view saved outputs.",
        "warning": None,
    }


def hub_visibility(hub: Any, project_id: str, actor_uid: str | None = None) -> dict[str, Any]:
    """Who can see saved outputs of ``project_id`` on a hub, with a clear
    warning whenever anyone besides ``actor_uid`` (and hub admins) can view them."""
    sharing = getattr(hub, "sharing", None)
    users = getattr(hub, "users", None)
    if sharing is None:
        return {
            "shared": False,
            "general": "private",
            "owner": None,
            "members": [],
            "active_links": 0,
            "group": None,
            "summary": "Sharing is off on this hub (EXUVIA_SHARING=off); anyone who can sign in sees saved outputs.",
            "warning": None,
        }
    rules = sharing.rules(project_id, fresh=True)
    now = time.time()
    links = [
        lk for lk in sharing.links(project_id)
        if lk.get("expires_at") is None or lk["expires_at"] > now
    ]
    owner_info: dict[str, Any] | None = None
    if rules.owner_id and users is not None:
        u = users.get(rules.owner_id)
        if u is not None:
            owner_info = {"id": u.id, "name": u.name, "email": u.email}
    elif rules.owner_id:
        owner_info = {"id": rules.owner_id, "name": rules.owner_id, "email": None}

    members: list[dict[str, Any]] = []
    other_members: list[str] = []
    for principal, role in sorted(rules.members.items()):
        if principal.startswith("user:"):
            uid = principal[len("user:"):]
            u = users.get(uid) if users is not None else None
            label = u.name if u is not None else uid
            members.append({"principal": principal, "id": uid, "name": label, "email": u.email if u else None, "role": role})
            if uid != actor_uid:
                other_members.append(label)
        elif principal.startswith("email:"):
            email = principal[len("email:"):]
            members.append({"principal": principal, "id": None, "name": email, "email": email, "role": role})
            other_members.append(email)

    group_info: dict[str, Any] | None = None
    group_shared = False
    groups = getattr(hub, "groups", None)
    if groups is not None:
        g = groups.group_of(project_id, fresh=True)
        if g is not None:
            desc = groups.describe(g["id"])
            owner = desc.get("owner")
            g_others = [
                m["principal"]
                for m in groups.members(g["id"])
                if not (actor_uid and m["principal"] == f"user:{actor_uid}")
            ]
            if owner and owner.get("id") and owner["id"] != actor_uid:
                g_others.append(f"user:{owner['id']}")
            group_shared = bool(g_others)
            group_info = {"id": g["id"], "name": g["name"], "shared": group_shared}

    owner_is_other = bool(rules.owner_id and actor_uid and rules.owner_id != actor_uid)
    shared = (
        rules.general != "private"
        or bool(other_members)
        or bool(links)
        or group_shared
        or owner_is_other
    )

    parts: list[str] = []
    if rules.general == "edit":
        parts.append("everyone signed in on this hub (can edit)")
    elif rules.general == "view":
        parts.append("everyone signed in on this hub (can view)")
    if owner_is_other and owner_info:
        parts.append(f"owner {owner_info['name']}")
    if other_members:
        shown = ", ".join(other_members[:5])
        more = f" and {len(other_members) - 5} more" if len(other_members) > 5 else ""
        parts.append(f"{len(other_members)} member{'s' if len(other_members) != 1 else ''} ({shown}{more})")
    if links:
        parts.append(f"{len(links)} active share link{'s' if len(links) != 1 else ''}")
    if group_info and group_shared:
        parts.append(f"group {group_info['name']}")

    if not shared:
        who = owner_info["name"] if owner_info else "its owner"
        summary = f"Private to {who} (plus hub admins)."
        warning = None
    else:
        detail = "; ".join(parts)
        summary = f"Shared with {detail} (plus hub admins)."
        warning = (
            f"Saved outputs of this project are visible to other people ({detail}). "
            "Data fetched with your identity will be saved in this project and visible to them."
        )

    return {
        "shared": shared,
        "general": rules.general,
        "owner": owner_info,
        "members": members,
        "active_links": len(links),
        "group": group_info,
        "summary": summary,
        "warning": warning,
    }


def fresh_user_role(hub: Any, project_id: str, user: Any) -> str | None:
    """``user``'s live effective role on ``project_id`` (reading fresh from
    sharing and groups, never cached). Returns ``"owner"`` when sharing is off."""
    from .groups import PROJECT_ROLE
    from .sharing import higher

    if user is None or user.disabled:
        return None
    sharing = getattr(hub, "sharing", None)
    if sharing is None:
        return "owner"
    if user.role == "admin":
        return "owner"
    ident = auth.Identity(user=user.name, email=user.email, method="delegation", uid=user.id, role=user.role)
    role = sharing.rules(project_id, fresh=True).role_of(ident)
    groups = getattr(hub, "groups", None)
    if groups is not None:
        snap = groups.snapshot(fresh=True)
        gid = snap.project_group.get(project_id)
        if gid:
            role = higher(role, PROJECT_ROLE[groups._role_in(snap, gid, ident)])
    return role


def evaluate(ws: Any, node_name: str, *, record: dict[str, Any] | None = _UNSET) -> dict[str, Any]:
    """Evaluate the delegated schedule authorization for ``node_name`` against
    live user status, live edit access and live project files.

    Returns a dict including ``_user`` (the live ``User`` when ``status ==
    "active"``); pass through :func:`public` before sending over HTTP.
    """
    if record is _UNSET:
        record = ws.store.schedule_authorization(node_name)
    files = covered_files(ws.project.root, ws.graph, node_name)
    cur_hashes = file_hashes(files)
    cur_code_hash = code_hash(files)

    actor_uid = record["user_id"] if record is not None else auth.current_uid()
    visibility = (
        ws.visibility_info(actor_uid)
        if ws.visibility_info is not None
        else default_visibility(identifies_people=ws.user_lookup is not None)
    )

    if record is None:
        return {
            "node": node_name,
            "status": "none",
            "reason": None,
            "message": None,
            "reauthorize_hint": None,
            "authorized_by": None,
            "authorized_at": None,
            "revoked_at": None,
            "revoked_by": None,
            "approved_code_hash": None,
            "current_code_hash": cur_code_hash,
            "covered_files": sorted(files),
            "changed_files": [],
            "visibility": visibility,
            "_user": None,
        }

    uid = record["user_id"]
    user = ws.user_lookup(uid) if ws.user_lookup is not None else None
    display_name = user.name if user is not None else record["user_name"]
    auth_by = {"id": uid, "name": display_name, "email": user.email if user is not None else None}
    approved_files: dict[str, str] = record.get("covered_files") or {}
    diff_files = changed_files(approved_files, cur_hashes)
    hint = REAUTHORIZE_HINT.format(node=node_name)

    base = {
        "node": node_name,
        "authorized_by": auth_by,
        "authorized_at": record["authorized_at"],
        "revoked_at": record.get("revoked_at"),
        "revoked_by": record.get("revoked_by"),
        "approved_code_hash": record["code_hash"],
        "current_code_hash": cur_code_hash,
        "covered_files": sorted(files),
        "changed_files": diff_files,
        "visibility": visibility,
        "_user": None,
    }

    if record.get("revoked_at") is not None:
        return {
            **base,
            "status": "paused",
            "reason": "revoked",
            "message": f"Delegated execution as {display_name} was revoked. {hint}",
            "reauthorize_hint": hint,
        }

    if ws.user_lookup is None or user is None or user.disabled:
        return {
            **base,
            "status": "paused",
            "reason": "user_disabled",
            "message": f"Delegated execution is paused because {display_name} is disabled or no longer exists. {hint}",
            "reauthorize_hint": hint,
        }

    if ws.user_role is not None:
        role = ws.user_role(user)
        if not at_least(role, "editor"):
            return {
                **base,
                "status": "paused",
                "reason": "access_lost",
                "message": f"Delegated execution is paused because {display_name} no longer has edit access to this project. {hint}",
                "reauthorize_hint": hint,
            }

    if cur_code_hash != record["code_hash"]:
        what = ", ".join(diff_files[:5]) + (f" (+{len(diff_files) - 5} more)" if len(diff_files) > 5 else "")
        detail = f" ({what})" if what else ""
        return {
            **base,
            "status": "paused",
            "reason": "code_changed",
            "message": f"Delegated execution is paused because approved code or dependencies changed{detail}. {hint}",
            "reauthorize_hint": hint,
        }

    return {
        **base,
        "status": "active",
        "reason": None,
        "message": None,
        "reauthorize_hint": None,
        "_user": user,
    }


def public(ev: dict[str, Any]) -> dict[str, Any]:
    """Strip internal fields (``_user``) before returning over HTTP."""
    return {k: v for k, v in ev.items() if not k.startswith("_")}
