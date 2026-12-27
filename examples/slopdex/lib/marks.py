"""Which AI agent, if any, left its mark on a commit.

A mark is an agent's own account as the author, a trailer that names it, or
the line it adds to a message. A person called Claude or Devin is not a mark,
so a name alone counts only where no person would have it.
"""

from __future__ import annotations

import re

# The address or account an agent signs with, in an author or a trailer. Never
# a whole company's addresses: the people who work there commit too.
ADDRESSES = {
    "Claude": r"^(noreply|no-reply|claude|claude-code)@anthropic\.com$|^claude(-code)?\[bot\]$|\+claude\[bot\]@",
    "Cursor": r"^(cursoragent|agent|noreply|no-reply)@cursor\.(com|sh)$|^cursoragent$|^cursor\[bot\]$|\+cursor\[bot\]@",
    "Copilot": r"^copilot$|copilot-swe-agent|\+copilot@users\.noreply\.github\.com$|^(copilot|noreply\+copilot)@github\.com$",
    "Codex": r"^(noreply|no-reply|codex)@openai\.com$|chatgpt-codex-connector",
    "Gemini": r"gemini-code-assist|gemini-cli|^(noreply|gemini)@(gemini\.)?google\.com$",
    "Jules": r"google-labs-jules|^jules@google\.com$",
    "Devin": r"devin-ai-integration|^(noreply|devin)@(devin|cognition)\.ai$",
    "Lovable": r"lovable-dev\[bot\]|gpt-engineer-app\[bot\]|^(noreply|no-reply|bot)@lovable\.(dev|app)$",
    "v0": r"^v0(agent)?(\[bot\])?$|\+v0(agent)?(\[bot\])?@|^(v0|v0agent)@vercel\.com$|^(noreply|v0)@v0\.(dev|app)$",
    "Replit": r"replit-agent|^agent@replit\.com$",
    "Bolt": r"^bolt(-new)?(-by-stackblitz)?\[bot\]$|\+bolt(-new)?(-by-stackblitz)?\[bot\]@",
    "Aider": r"^(noreply|aider)@aider\.chat$",
    "opencode": r"^(noreply|no-reply|opencode)@opencode\.ai$|^opencode(-agent)?\[bot\]$|\+opencode(-agent)?\[bot\]@",
    "Amp": r"^(amp|noreply)@ampcode\.com$",
    "Factory Droid": r"factory-droid|^(droid|noreply)@factory\.ai$",
    "Warp": r"^agent@warp\.dev$",
    "Kiro": r"^kiro(-agent)?\[bot\]$|^(kiro|noreply)@kiro\.dev$",
    "Windsurf": r"^(cascade|windsurf|noreply)@(windsurf|codeium)\.com$",
}
# The name of an agent or a model in a trailer: one no person signs with.
NAMES = {
    "Claude": r"^claude[ -](code|opus|sonnet|haiku|fable|\d)|^claude:claude",
    "Cursor": r"^cursor( agent)?$",
    "Copilot": r"^(github )?copilot\b",
    "Codex": r"^(openai )?codex\b|^(chat)?gpt-?\d",
    "Gemini": r"^gemini([ -](cli|code|\d|pro|flash).*)?$",
    "Devin": r"^devin ai$",
    "Replit": r"^replit agent$",
    "Aider": r"^aider\b",
    "opencode": r"^opencode$",
    "Amp": r"^amp$",
    "Factory Droid": r"^factory droid$|^droid$",
    "Warp": r"^warp$",
    "Kiro": r"^kiro\b",
    "Windsurf": r"^(windsurf|cascade)\b",
}
# Lines agents add to a message besides a co-author.
LINES = {
    "Claude": r"generated with \[?claude code|^claude-session: ",
    "Codex": r"generated (with|by) \[?(openai )?codex",
    "Gemini": r"generated (with|by) \[?gemini",
    "opencode": r"generated with \[?opencode",
    "Replit": r"^replit-commit-author: agent",
    "Amp": r"^amp-thread-id: ",
    "Cursor": r"^made-with: \[?cursor|made with \[?cursor",
}
BOTS = re.compile(
    r"dependabot|renovate|github-actions|semantic-release|release-please|pre-commit-ci|greenkeeper|snyk-bot"
    r"|allcontributors|imgbot|codecov|mergify|web-flow\[bot\]"
)
MERGE = re.compile(r"^merge (pull request|branch|branches|remote-tracking|tag|commit)\b|^merge \S+ into \S+$", re.I)
TRAILER = re.compile(r"^\s*(?:co-authored-by|assisted-by|generated-by|co-developed-by):\s*([^<\n]*?)\s*(?:<([^>\n]*)>)?\s*$", re.I | re.M)

_ADDRESSES = {agent: re.compile(p, re.I) for agent, p in ADDRESSES.items()}
_NAMES = {agent: re.compile(p, re.I) for agent, p in NAMES.items()}
_LINES = {agent: re.compile(p, re.I | re.M) for agent, p in LINES.items()}


def _matching(patterns: dict[str, re.Pattern[str]], text: str | None) -> set[str]:
    return {agent for agent, p in patterns.items() if p.search(text)} if text else set()


def marks(message: str, name: str | None, email: str | None, login: str | None) -> dict[str, str]:
    """The agents marked on a commit, each with where: ``author``, ``trailer`` or ``message``."""
    found: dict[str, str] = {}
    for agent in _matching(_LINES, message):
        found[agent] = "message"
    for who, address in TRAILER.findall(message):
        for agent in _matching(_ADDRESSES, address.strip()) | _matching(_NAMES, who.strip()):
            found[agent] = "trailer"
    signed = _matching(_ADDRESSES, email) | _matching(_ADDRESSES, login) | _matching(_NAMES, name)
    if name and name.lower().endswith("(aider)"):
        signed.add("Aider")
    if name and name.endswith("[bot]"):
        signed |= _matching(_ADDRESSES, name)
    for agent in signed:
        found[agent] = "author"
    return found


def signatures(message: str, name: str | None, email: str | None, login: str | None) -> list[str]:
    """What the marks on a commit are signed with, to check them by: never a person's own name or address."""
    found = marks(message, name, email, login)
    signed = [f"{agent}: a line in the message" for agent, where in found.items() if where == "message"]
    for who, address in TRAILER.findall(message):
        if _matching(_ADDRESSES, address.strip()):
            signed.append(address.strip())
        elif _matching(_NAMES, who.strip()):
            signed.append(who.strip())
    signed += [s for s in (email, login) if _matching(_ADDRESSES, s)][:1]
    if "author" in found.values() and not (_matching(_ADDRESSES, email) or _matching(_ADDRESSES, login)):
        signed.append("(aider)" if (name or "").lower().endswith("(aider)") else str(name))
    return sorted(set(signed))


def kind(message: str, name: str | None, email: str | None, login: str | None) -> str:
    """``agent``, ``merge``, ``bot`` (a routine one, not an AI) or ``unmarked``."""
    if BOTS.search(" ".join(filter(None, (name, email, login))).lower()):
        return "bot"
    if MERGE.search(message.partition("\n")[0].strip()):
        return "merge"
    return "agent" if marks(message, name, email, login) else "unmarked"
