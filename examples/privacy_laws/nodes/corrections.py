import exuvia


@exuvia.node(
    key=["state", "field"],
    rows_from={"node": "judged", "show": ["value", "verdict", "better_value", "quote", "url"]},
    editable={
        "state": "text",
        "field": {"choices": ["effective_date", "threshold", "cure_days"]},
        "value": {"type": "text", "override": True, "help": "A date (YYYY-MM-DD), a whole number, none, or no law"},
        "source": {"type": "text", "help": "The page that shows it"},
        "note": {"type": "text", "help": "Why, for whoever reads this next year"},
    },
)
def corrections():
    """What a person found to be otherwise. It stands over what the models find, in this run and every later one."""
