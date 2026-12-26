"""Read one filing's risk factors for themes, and keep only what the filing really says."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Literal

from exuvia import llm

SYSTEM = """You read the risk factors of a company's annual report for an investment research team.
Record which themes the company itself raises, using the definitions given. Rules:
- At most one entry per theme: where it is discussed most. Leave a theme out if the filing does not raise it.
- weight: 3 when it has a risk factor of its own that is specific to this company, 2 when it is discussed as a real exposure, 1 when it is only named in a list or in boilerplate.
- summary: one plain sentence on this company's own exposure, without repeating the theme's name.
- quote: one or two consecutive sentences copied exactly from the filing, that show it. Never join separate passages and never use "...".
- new_topics: up to 5 specific topics the filing gives a risk factor or a paragraph of its own that none of the themes covers. Name each in 2 to 4 words that would suit another company too. Skip the topics every company lists (competition, litigation, taxes, reputation, acquisitions)."""


@dataclass
class Mention:
    theme: str
    weight: Literal[1, 2, 3]
    summary: str
    quote: str


@dataclass
class Topic:
    topic: str
    quote: str


def plain(text: str) -> str:
    """Text to compare by: one kind of quote mark, dash and space."""
    text = text.translate(str.maketrans("“”‘’–—", "\"\"''--"))
    return re.sub(r"\s+", " ", text).strip().lower()


def exact(quote: str, filing: str) -> str | None:
    """The quote if ``filing`` (as ``plain`` text) has it word for word, else its longest sentence
    that it has: a model sometimes copies two sentences and leaves out the one between them."""
    if plain(quote) and plain(quote) in filing:
        return quote.strip()
    sentences = re.split(r"(?<=[.;:!?])\s+", quote.strip())
    return max((s for s in sentences if len(s) >= 40 and plain(s) in filing), key=len, default=None)


def recipe(themes: dict[str, str], model: str) -> str:
    """Stands for everything but the filing that a reading depends on."""
    return hashlib.sha256(f"{model}{SYSTEM}{themes}".encode()).hexdigest()[:12]


def read(company: str, text: str, themes: dict[str, str], model: str) -> dict[str, Any]:
    """``{"mentions": [...], "topics": [...], "dropped": n, "usage": {...}}``."""

    def record(mentions: list[Mention], new_topics: list[Topic]) -> None:
        """Record what the filing raises."""

    listed = "\n".join(f"- {theme}: {counts}" for theme, counts in themes.items())
    run = llm.run_tools(
        f"Company: {company}\n\nThemes:\n{listed}\n\nRisk factors:\n{text}",
        tools={"record": record}, finish="record", system=SYSTEM, max_turns=2, max_tokens=24000, timeout=240, model=model,
    )
    if run.answer is None:
        raise RuntimeError(f"no answer for {company}: {run.stopped}")
    filing = plain(text)
    mentions, topics, dropped = {}, {}, 0
    for m in run.answer["mentions"]:
        m = m if isinstance(m, dict) else vars(m)
        quote = exact(m["quote"], filing)
        if quote and m["theme"] in themes and m["theme"] not in mentions:
            mentions[m["theme"]] = {**m, "quote": quote}
        else:
            dropped += 1
    for t in run.answer["new_topics"]:
        t = t if isinstance(t, dict) else vars(t)
        quote = exact(t["quote"], filing)
        if quote:
            topics[t["topic"].strip()] = {**t, "quote": quote}
        else:
            dropped += 1
    return {"mentions": list(mentions.values()), "topics": list(topics.values()), "dropped": dropped, "usage": run.usage}
