"""What customers write in about, and what each problem costs the shop a month, as a model estimates it."""
import exuvia

COMPLAINTS = [
    # problem, messages this month, estimated cost
    ("Mugs chipped in the post", 64, 1900),
    ("Wrong colour sent", 41, 1240),
    ("Parcel left in the rain", 38, 960),
    ("Teapot lid doesn't fit", 35, 420),
    ("Gift note missing", 29, 310),
    ("Discount code refused", 27, 680),
    ("Espresso set too loud", 18, 540),
    ("Refund took too long", 16, 760),
]


@exuvia.node(key="problem")
def complaints():
    import pandas as pd

    return pd.DataFrame(COMPLAINTS, columns=["problem", "messages", "cost"])
