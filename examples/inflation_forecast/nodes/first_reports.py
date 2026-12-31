"""The change in prices as first reported. The Cleveland Fed keeps each figure as it was on the day."""

import exuvia

URL = "https://www.clevelandfed.org/-/media/files/webcharts/inflationnowcasting/nowcast_month.json"
MEASURES = {"Actual Core CPI Inflation": "core", "Actual CPI Inflation": "headline"}


@exuvia.node(key=["month", "measure"], schedule="17 10 * * *")
def first_reports():
    import httpx
    import pandas as pd

    r = httpx.get(URL, params={"sc_lang": "en"}, timeout=60, follow_redirects=True)
    r.raise_for_status()
    rows = []
    for chart in r.json():
        year, month = chart["chart"]["subcaption"].split("-")
        for line in chart["dataset"]:
            values = [v["value"] for v in line["data"] if v.get("value")]
            if line["seriesname"] in MEASURES and values:
                rows.append((f"{year}-{int(month):02d}", MEASURES[line["seriesname"]], float(values[0])))
    return pd.DataFrame(rows, columns=["month", "measure", "actual"])
