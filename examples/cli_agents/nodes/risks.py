"""Independently identify weaknesses and ways to test assumptions."""

import exuvia
from lib.agents import ask


@exuvia.node(timeout=300)
def risks(brief):
    return ask("Identify the two biggest risks and give a cheap test for each.", brief)
