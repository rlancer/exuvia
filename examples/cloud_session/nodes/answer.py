"""The cloud session pushes its answer here, with the hash of the brief it read."""

import exuvia


@exuvia.node(push=True)
def answer():
    ...
