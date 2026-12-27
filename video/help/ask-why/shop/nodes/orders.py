"""Every line of every order: what was bought, where and for how much, from the shop's export."""
import exuvia


@exuvia.node(key=["order_id"])
def orders():
    import pandas as pd

    return pd.read_csv("data/orders.csv", parse_dates=["date"])
