"""Start one Claude Code cloud session for this brief, and keep its link."""

import os

import exuvia
from lib.cloud import start


# Each request that gets through starts a session, and there is no idempotency
# key: a retry could start a second one, so this node never retries by itself.
@exuvia.node(retries=0, timeout=120)
def session(brief):
    return start(brief, os.environ.get("ROUTINE_FIRE_URL"), os.environ.get("ROUTINE_FIRE_TOKEN"))
