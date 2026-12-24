"""Propose a concrete plan using the constraints in the brief."""

import exuvia
from lib.agents import ask


@exuvia.node(timeout=300)
def proposal(brief):
    return ask("Propose a practical plan and a measurable success criterion.", brief)
