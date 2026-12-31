import exuvia
import pandas as pd

STATES = """Alabama Alaska Arizona Arkansas California Colorado Connecticut Delaware Florida Georgia Hawaii Idaho Illinois Indiana
Iowa Kansas Kentucky Louisiana Maine Maryland Massachusetts Michigan Minnesota Mississippi Missouri Montana Nebraska Nevada
New_Hampshire New_Jersey New_Mexico New_York North_Carolina North_Dakota Ohio Oklahoma Oregon Pennsylvania Rhode_Island
South_Carolina South_Dakota Tennessee Texas Utah Vermont Virginia Washington West_Virginia Wisconsin Wyoming"""


@exuvia.node(key="state")
def states():
    """The states to cover. Everything after starts from this list, so a state nobody found anything on still shows."""
    return pd.DataFrame({"state": [s.replace("_", " ") for s in STATES.split()]})
