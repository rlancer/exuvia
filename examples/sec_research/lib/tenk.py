"""The parts of a 10-K worth searching, as plain paragraphs, and those cut into passages."""

from __future__ import annotations

import html
import re

# Where each part starts, and the headings that can end it.
PARTS = {
    "Risk factors": (r"item\s*1a\b", r"item\s*(1b|1c|2)\b"),
    "Management's discussion": (r"item\s*7\b(?!\s*a)", r"item\s*(7a|8)\b"),
}
SHORTEST = 5_000  # characters: less is a heading in the contents, or "see page 46"
BLOCK = re.compile(r"(?i)</(p|div|h[1-6]|li|tr|table)\s*>|<br\s*/?>")


def lines_of(document: str) -> list[str]:
    """A filing's HTML as lines of text, one per paragraph, heading or table row."""
    document = re.sub(r"(?is)<(script|style|ix:header|head)\b.*?</\1\s*>", " ", document)
    document = re.sub(r"\s+", " ", document)
    document = BLOCK.sub("\n", re.sub(r"(?i)</t[dh]\s*>", " ", document))
    text = html.unescape(re.sub(r"<[^>]*>", "", document))
    lines = (re.sub(r"[\s\u200b]+", " ", line).strip() for line in text.split("\n"))
    # A row of figures or a page number says nothing without its table.
    return [line for line in lines if sum(c.isalpha() for c in line) > len(line) / 2]


def parts_of(document: str) -> dict[str, str]:
    """``{part: text}`` for the parts found. A company may put its management's
    discussion in an exhibit, and then that part is not in the filing itself."""
    lines = lines_of(document)
    found = {}
    for part, (start, end) in PARTS.items():
        # Its number also stands in the contents and in references: the part is the longest stretch.
        best = ""
        for i, line in enumerate(lines):
            if re.match(start, line, re.IGNORECASE):
                stop = next((j for j in range(i + 1, len(lines)) if re.match(end, lines[j], re.IGNORECASE)), i)
                best = max(best, "\n".join(lines[i + 1 : stop]), key=len)
        if len(best) >= SHORTEST:
            found[part] = best
    return found


def passages_of(text: str, size: int = 1400) -> list[str]:
    """``text`` in passages of about ``size`` characters, cut between paragraphs or sentences."""
    pieces = [
        piece
        for line in text.split("\n")
        for piece in ([line] if len(line) <= size else re.split(r"(?<=[.;]) (?=[A-Z•])", line))
    ]
    passages, current = [], ""
    for piece in pieces:
        if current and len(current) + len(piece) > size:
            passages.append(current)
            current = ""
        current = f"{current}\n{piece}" if current else piece
    return [*passages, current] if current else passages
