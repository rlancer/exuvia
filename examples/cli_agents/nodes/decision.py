"""Weigh both reviews against the original request."""

import exuvia
from lib.agents import ask


@exuvia.node(timeout=300)
def decision(brief, proposal, risks):
    return ask(
        "Reconcile the proposal and risks. Give a recommendation, first step and stop condition.",
        brief, proposal=proposal, risks=risks,
    )
