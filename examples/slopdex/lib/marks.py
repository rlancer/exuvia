"""Which AI agent, if any, left its mark on a commit.

A mark is an agent's own account as the author, a trailer that names it, or
a dedicated credit line. A human author display name alone is insufficient.
"""

from __future__ import annotations

import re

# The address or account an agent signs with, in an author or a trailer. Never
# a whole company's addresses: the people who work there commit too.
# These expressions match the whole identity, after normalizing GitHub noreply aliases.
ADDRESSES = {
    "OpenHands": r"openhands(?:-agent)?\[bot\]|openhands-agent|(?:openhands|noreply)@all-hands\.dev",
    "Cline": r"cline(?:-cloud)?\[bot\]|(?:cline|noreply)@cline\.bot",
    "Roo Code": r"roo-code\[bot\]",
    "Claude": r"(noreply|no-reply|claude|claude-code)@anthropic\.com|claude(-code)?\[bot\]",
    "Cursor": r"(cursoragent|agent|noreply|no-reply)@cursor\.(com|sh)|cursoragent|cursor\[bot\]",
    "Copilot": r"copilot|copilot-swe-agent(\[bot\])?|(copilot|noreply\+copilot)@github\.com",
    "Codex": r"(noreply|no-reply|codex)@openai\.com|chatgpt-codex-connector(\[bot\])?",
    "Gemini": r"gemini-(code-assist|cli)(\[bot\])?|(noreply|gemini)@(gemini\.)?google\.com",
    "Jules": r"google-labs-jules(\[bot\])?|jules@google\.com",
    "Devin": r"devin-ai-integration(\[bot\])?|(noreply|devin)@(devin|cognition)\.ai",
    "Lovable": r"(lovable-dev|gpt-engineer-app)\[bot\]|(noreply|no-reply|bot)@lovable\.(dev|app)",
    "v0": r"v0(agent)?(\[bot\])?|(v0|v0agent)@vercel\.com|(noreply|v0)@v0\.(dev|app)",
    "Replit": r"replit-agent(\[bot\])?|agent@replit\.com",
    "Bolt": r"bolt(-new)?(-by-stackblitz)?\[bot\]",
    "Aider": r"(noreply|aider)@aider\.chat",
    "opencode": r"(noreply|no-reply|opencode)@opencode\.ai|opencode(-agent)?\[bot\]",
    "Amp": r"(amp|noreply)@ampcode\.com",
    "Factory Droid": r"factory-droid(\[bot\])?|(droid|noreply)@factory\.ai",
    "Warp": r"agent@warp\.dev",
    "Kiro": r"kiro(-agent)?\[bot\]|(kiro|noreply)@kiro\.dev",
    "Windsurf": r"(cascade|windsurf|noreply)@(windsurf|codeium)\.com",
}
# Exact credit in a trailer. Never apply a bare tool name to a human author.
NAMES = {
    "Claude": r"^claude[ -]code$",
    "Cursor": r"^cursor( agent)?$",
    "Copilot": r"^(github )?copilot( coding agent)?$",
    "Codex": r"^(openai )?codex( cli)?$",
    "Gemini": r"^gemini[ -](cli|code assist)$",
    "Devin": r"^devin ai$",
    "Replit": r"^replit agent$",
    "Aider": r"^aider$",
    "opencode": r"^opencode$",
    "Amp": r"^amp$",
    "Factory Droid": r"^factory droid$",
    "Warp": r"^warp$",
    "Kiro": r"^kiro( agent)?$",
    "Windsurf": r"^(windsurf|cascade)$",
    "OpenHands": r"^openhands$",
    "Cline": r"^cline$",
    "Roo Code": r"^roo[ -]?code$",
    "Lovable": r"^lovable$",
    "Jules": r"^google jules$",
    "v0": r"^v0 by vercel$",
    "Bolt": r"^bolt\.new$",
}
MODELS = {
    "GPT": r"^(?:chat)?gpt-?\d",
    "Claude": r"^claude[ -](opus|sonnet|haiku|fable|\d)",
    "Gemini": r"^gemini[ -](\d|pro|flash)",
}
# Only a dedicated credit line counts. Mentions in prose and quotes do not.
LINES = {agent: r"^[ \t]*(?:🤖\s*)?generated (?:with|by) \[?(?:" + name[1:-1] + r")(?:\]?\(https?://\S+\)|\]?)\s*$"
         for agent, name in NAMES.items()}
LINES["Claude"] += r"|^claude-session: https://claude\.ai/code/session[\w-]+\s*$"
LINES["Replit"] += r"|^replit-commit-author: agent\s*$"
LINES["Amp"] += r"|^amp-thread-id: \S+\s*$"
LINES["Cursor"] += r"|^made(?:-| )with:? \[?cursor(?:\]?\(https?://\S+\)|\]?)\s*$"
BOTS = re.compile(
    r"dependabot|renovate|github-actions|semantic-release|release-please|pre-commit-ci|greenkeeper|snyk-bot"
    r"|allcontributors|imgbot|codecov|mergify|web-flow"
)
MERGE = re.compile(r"^merge (pull request|branch|branches|remote-tracking|tag|commit)\b|^merge \S+ into \S+$", re.I)
TRAILER = re.compile(
    r"^[ \t]*(co-authored-by|assisted-by|generated-by|co-developed-by):[ \t]*([^<\n]*?)[ \t]*(?:<([^>\n]*)>)?\s*$",
    re.I | re.M,
)

_ADDRESSES = {agent: re.compile(p, re.I) for agent, p in ADDRESSES.items()}
_NAMES = {agent: re.compile(p, re.I) for agent, p in NAMES.items()}
_MODELS = {agent: re.compile(p, re.I) for agent, p in MODELS.items()}
_LINES = {agent: re.compile(p, re.I | re.M) for agent, p in LINES.items()}


def _account(value: str | None) -> set[str]:
    if not value:
        return set()
    alias = re.fullmatch(r"(?:\d+\+)?([^@]+)@users\.noreply\.github\.com", value, re.I)
    identity = alias[1] if alias else value
    return {agent for agent, pattern in _ADDRESSES.items() if pattern.fullmatch(identity)}


def _matching(patterns: dict[str, re.Pattern[str]], text: str | None) -> set[str]:
    return {agent for agent, p in patterns.items() if p.search(text)} if text else set()


def _strip_trailer_note(text: str) -> str:
    """Drop trailing parenthetical/bracket metadata or sentence notes (preserving domains like bolt.new)."""
    return re.split(r"\s*[\(\[]|\.\s+", text.strip(), maxsplit=1)[0].rstrip(".").strip()


def _trailer_agents(key: str, who: str, address: str) -> set[str]:
    if credited := _account(address.strip()):
        return credited
    who = who.strip()
    head = _strip_trailer_note(who)
    credited = _matching(_NAMES, head)
    if via := re.search(r"\bvia\s+(.+)$", who, re.I):
        credited |= _matching(_NAMES, _strip_trailer_note(via.group(1)))
    # Tool:model is an explicit tool credit, unlike the model name alone.
    if who.lower().startswith("claude:claude"):
        credited.add("Claude")
    # Bare "Devin" in an explicit assistance trailer with no personal email
    # (e.g. "Assisted-by: Devin (model: unknown, autonomous)"), never Co-authored-by.
    if key.lower() != "co-authored-by" and not address.strip() and re.fullmatch(r"devin", head, re.I):
        credited.add("Devin")
    return credited


def models(message: str) -> list[str]:
    return sorted({model for _, who, _ in TRAILER.findall(message) for model in _matching(_MODELS, who.strip())})


def marks(message: str, name: str | None, email: str | None, login: str | None) -> dict[str, str]:
    """The agents marked on a commit, each with where: ``author``, ``trailer`` or ``message``."""
    found: dict[str, str] = {}
    if re.search(r"generated |claude-session:|replit-commit-author:|amp-thread-id:|made[- ]with", message, re.I):
        for agent in _matching(_LINES, message):
            found[agent] = "message"
    for key, who, address in TRAILER.findall(message):
        for agent in _trailer_agents(key, who, address):
            found[agent] = "trailer"
    signed = _account(email) | _account(login)
    if name and name.lower().endswith("(aider)"):
        signed.add("Aider")
    if name and name.endswith("[bot]"):
        signed |= _account(name)
    for agent in signed:
        found[agent] = "author"
    return found


def signatures(message: str, name: str | None, email: str | None, login: str | None) -> list[str]:
    """What the marks on a commit are signed with, to check them by: never a person's own name or address."""
    found = marks(message, name, email, login)
    signed = [f"{agent}: a line in the message" for agent, where in found.items() if where == "message"]
    for key, who, address in TRAILER.findall(message):
        if _account(address.strip()):
            signed.append(address.strip())
        elif _trailer_agents(key, who, address) or _matching(_MODELS, who.strip()):
            signed.append(re.split(r"\.\s+", who.strip(), maxsplit=1)[0].rstrip("."))
    signed += [s for s in (email, login) if _account(s)][:1]
    if "author" in found.values() and not (_account(email) or _account(login)):
        signed.append("(aider)" if (name or "").lower().endswith("(aider)") else str(name))
    return sorted(set(signed))


def excluded(message: str, name: str | None, email: str | None, login: str | None, parents: int | None = None) -> str | None:
    """Return the reason for exclusion, with a subject fallback for old records."""
    bots = {
        token
        for value in (name, email, login)
        if value
        if BOTS.fullmatch(token := value.lower().split("@")[0].split("+")[-1].removesuffix("[bot]"))
    }
    # Coding agents run inside GitHub Actions can resolve to github-actions[bot]
    # via the noreply numeric ID even when the commit explicitly credits an agent.
    if bots and not (bots <= {"github-actions", "web-flow"} and (marks(message, name, email, login) or models(message))):
        return "bot"
    merge = parents > 1 if parents is not None else MERGE.search(message.partition("\n")[0].strip())
    if merge:
        return "merge"
    return None


def kind(message: str, name: str | None, email: str | None, login: str | None, parents: int | None = None) -> str:
    return excluded(message, name, email, login, parents) or (
        "agent" if marks(message, name, email, login) or models(message) else "unmarked"
    )


def classify(c: dict):
    author = c["author"] or {}
    who = (c["message"], author.get("name"), author.get("email"), (author.get("user") or {}).get("login"))
    skip = excluded(*who, (c.get("parents") or {}).get("totalCount"))
    found = {} if skip else marks(*who)
    credited = bool(found or (not skip and models(c["message"])))
    return who, skip or ("agent" if credited else "unmarked"), found
