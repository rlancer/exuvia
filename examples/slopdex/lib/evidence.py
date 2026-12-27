"""Signals outside the commit count. Keep platform names only, never PR text or URLs."""

import re

# Links and bot identities can credit a review or a referenced task. A branch
# prefix alone is weaker still. Neither tells us which commits an agent wrote.
PR_FIELDS = """
    pullRequests(first: 20, states: [MERGED], orderBy: {field: UPDATED_AT, direction: DESC}) {
      nodes { body headRefName author { __typename login } }
    }
"""
LINKS = {
    "Codex": r"chatgpt\.com/codex/(?:tasks?|shared)/",
    "Claude": r"claude\.ai/code/session",
    "Cursor": r"(?:www\.)?cursor\.com/(?:agents|background-agent)/",
    "Devin": r"app\.devin\.ai/sessions/",
    "Jules": r"jules\.google\.com/(?:task|session)/",
}
BOTS = {
    "copilot-swe-agent": "Copilot",
    "chatgpt-codex-connector": "Codex",
    "google-labs-jules": "Jules",
    "devin-ai-integration": "Devin",
    "cursor": "Cursor",
    "claude": "Claude",
    "claude-code": "Claude",
    "openhands": "OpenHands",
    "openhands-agent": "OpenHands",
    "factory-droid": "Factory Droid",
    "cline": "Cline",
    "cline-cloud": "Cline",
}
BRANCHES = {a.lower(): a for a in ("Claude", "Codex", "Copilot", "Cursor", "Devin", "Jules", "OpenHands", "Cline")}


def workflow(n: dict) -> dict:
    prs = n.get("pullRequests")
    if prs is None:
        return {"prs_read": None, "pr_agents": None, "branch_agents": None}
    nodes = [pr for pr in (prs.get("nodes") or []) if pr]
    agents, branches = set(), set()
    for pr in nodes:
        author = pr.get("author") or {}
        if author.get("__typename") == "Bot":
            agent = BOTS.get((author.get("login") or "").lower().removesuffix("[bot]"))
            if agent:
                agents.add(agent)
        for agent, url in LINKS.items():
            if re.search(r"https://" + url + r"[\w-]+", pr.get("body") or "", re.I):
                agents.add(agent)
        prefix, _, suffix = (pr.get("headRefName") or "").lower().partition("/")
        if suffix and prefix in BRANCHES:
            branches.add(BRANCHES[prefix])
    return {"prs_read": len(nodes), "pr_agents": sorted(agents), "branch_agents": sorted(branches)}

# Only platform-specific paths. AGENTS.md is intentionally shared.
CONFIGS = {
    "Claude": {"CLAUDE.md", ".claude"},
    "Cursor": {".cursor", ".cursorrules"},
    "Copilot": {".github/copilot-instructions.md"},
    "Gemini": {"GEMINI.md"},
    "Cline": {".clinerules"},
    "Roo Code": {".roo", ".roorules"},
    "OpenHands": {".openhands"},
    "Windsurf": {".windsurf", ".windsurfrules"},
    "Kiro": {".kiro"},
    "Codex": {".codex"},
    "opencode": {"opencode.json"},
    "Aider": {".aider.conf.yml"},
}
