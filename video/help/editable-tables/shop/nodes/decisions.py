import exuvia


@exuvia.node(
    key="problem",
    rows_from="complaints",
    editable={
        "problem": "text",
        "decision": ["fix", "watch", "ignore"],
        "cost": {"type": "number", "override": True},
        "note": "text",
    },
)
def decisions():
    """What we decided about each complaint."""
