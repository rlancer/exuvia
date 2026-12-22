"""The name of every object, one to a line, in the order of `sky_pack`."""

from __future__ import annotations

import exuvia
import pandas as pd


@exuvia.node(key=["objects"])
def name_pack(objects: pd.DataFrame) -> pd.DataFrame:
    o = objects.sort_values(["start_date", "object_id"], kind="stable")
    names = o["name"].str.replace(r"\s+", " ", regex=True)
    return pd.DataFrame([{"objects": len(o), "names": "\n".join(names)}])
