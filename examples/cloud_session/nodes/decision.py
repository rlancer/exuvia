"""Accept the answer only when it belongs to the current brief."""

import exuvia
from lib.cloud import accept


@exuvia.node()
def decision(brief, answer):
    return accept(brief, answer)
