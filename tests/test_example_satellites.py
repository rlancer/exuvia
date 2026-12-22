"""examples/satellites: the project loads, and its nodes sort out what is up, what came down and what broke up."""

from __future__ import annotations

import asyncio
import base64
import shutil
from datetime import date
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from exuvia.server import create_app
from exuvia.workspace import Workspace

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "satellites"
# A few objects in place of the public catalog, written as it writes them, so that the test needs no network.
# (650e0 is a double, as the nodes make; 650.0 would be a decimal.)
LATEST = """-- key: object_id
select * from (values
    ('S00001', '-', 'R2', 'Rocket', '1957 Oct  4', 'SU', '1957 Oct  4 1933', 'Reentered', '1957 Dec  1 1000?', null, null),
    ('S00002', '-', 'P', '1-y ISZ', '1957 Oct  4', 'SU', '1957 Oct  4 1933', 'Reentered', '1958 Jan  4?', null, null),
    ('S00005', '-', 'P', 'Vanguard I', '1958 Mar 17', 'US', '1958 Mar 17', 'In Earth orbit', '-', 650e0, 3800e0),
    ('S00010', '-', 'P', 'FY-1C', '1999 May 10', 'CN', '1999 May 10', 'In Earth orbit', '-', 800e0, 820e0),
    ('S00020', 'A', 'P', 'JWST', '2021 Dec 25', 'US', '2021 Dec 25', 'In solar orbit', '2022 Jan  1', null, null),
    ('S00030', '-', 'C', 'Cover', '1966 Jan', 'US', '1966', 'Lost', '-', null, null),
    ('S00040', '-', 'P', 'Backward', '1970 Jan 20', 'US', '1970 Jan 20', 'Reentered', '1970 Jan 10', null, null),
    ('A00001', '-', 'C', 'Never on its own', '1957 Oct  4', 'SU', '1957 Oct  4', 'Reentered', '1957 Oct 5', null, null)
) t(object_id, active, type, name, launched, state, separated, status, ended, perigee_km, apogee_km)
union all
select 'S' || (1000 + i), '-', 'D', 'deb FY-1C', '1999 May 10', 'CN', '2007 Jan 11 2228',
    case when i < 20 then 'Reentered' else 'In Earth orbit' end, case when i < 20 then '2010 Jun  1' else '-' end,
    case when i >= 20 then 700e0 end, case when i >= 20 then 900e0 end
from range(120) r(i)
"""
FIRST_SEEN = """-- key: object_id
select * from (values
    ('S00001', 'Rocket', null, null, 215e0, 939e0, 65e0),
    ('S00002', '1-y ISZ', null, null, 215e0, 939e0, 65e0),
    ('S00005', 'Vanguard I', null, null, 650e0, 3960e0, 34e0),
    ('S00010', 'FY-1C', null, null, 850e0, 870e0, 99e0)
) t(object_id, name, given_name, parent_id, perigee_km, apogee_km, inclination)
union all
select 'S' || (1000 + i), 'deb FY-1C', null, 'S00010', 800e0, 900e0, 99e0 from range(120) r(i)
"""


def test_project_structure():
    with TestClient(create_app(EXAMPLE)) as client:
        project = client.get("/api/project").json()
        assert {n["name"] for n in project["nodes"]} == {
            "first_seen", "latest", "objects", "population", "breakups", "countries", "fleets", "sky_pack", "name_pack",
        }  # fmt: skip
        view = next(v for v in project["views"] if v["name"] == "since_sputnik")
        assert view["parse_error"] is None
        assert set(view["reads"]) == {"sky_pack", "name_pack", "breakups", "countries", "fleets"}
        # An invalid manifest is skipped without a word (#669), so ask for it by name.
        catalog = client.get("/api/catalogs/gcat").json()
        assert {t["name"] for t in catalog["tables"]} == {"satcat", "satcat100k", "satcat270k", "currentcat"}


def test_what_became_of_each_object(tmp_path):
    root = tmp_path / "satellites"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns(".exuvia", "dist"))
    (root / "nodes" / "latest.sql").write_text(LATEST, encoding="utf-8")
    (root / "nodes" / "first_seen.sql").write_text(FIRST_SEEN, encoding="utf-8")

    async def run():
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            await ws.run(["population", "sky_pack", "name_pack"])
        finally:
            ws.store.close()

    asyncio.run(run())
    with TestClient(create_app(root)) as client:

        def table(sql: str) -> list[dict]:
            found = client.post("/api/query", json={"sql": sql}).json()
            return [dict(zip([c["name"] for c in found["columns"]], r, strict=True)) for r in found["rows"]]

        objects = {o["object_id"]: o for o in table("select * replace (start_date::varchar as start_date, end_date::varchar as end_date) from objects")}
        breakups = table("select * replace (broke_up::varchar as broke_up) from breakups")
        up = table("select sum(in_orbit)::int as n from population where month = date '2021-12-01'")
        (pack,) = table("select * from sky_pack")
        (names,) = table("select * from name_pack")

    assert len(objects) == 127 and "A00001" not in objects
    assert {i: objects[i]["fate"] for i in ("S00002", "S00005", "S00020", "S00030")} == {"S00002": "down", "S00005": "up", "S00020": "left", "S00030": "lost"}
    # A day the catalog is unsure of is still a day, and nothing comes down before it went up.
    assert objects["S00002"]["end_date"] == "1958-01-04"
    assert objects["S00040"]["end_date"] == objects["S00040"]["start_date"] == "1970-01-20"
    assert objects["S00002"]["first_km"] == 577 and objects["S00005"]["latest_km"] == 2225
    # The latest orbit if there is one, or else the first: (3800 - 650) / (3800 + 650 + 12742), and 724 / (1154 + 12742).
    assert objects["S00005"]["eccentricity"] == 0.1832 and objects["S00002"]["eccentricity"] == 0.0521

    (breakup,) = breakups
    assert (breakup["name"], breakup["pieces"], breakup["still_up"]) == ("FY-1C", 120, 100)
    assert (breakup["broke_up"], breakup["parent_km"]) == ("2007-01-11", 860)
    # Vanguard, FY-1C and what is left of its pieces.
    assert up == [{"n": 102}]

    # The view unpacks these: the same dates, heights and fates have to come out.
    def column(name: str, dtype: str) -> np.ndarray:
        return np.frombuffer(base64.b64decode(pack[name]), dtype).astype(int)

    order = sorted(objects.values(), key=lambda o: (o["start_date"], o["object_id"]))
    days = lambda iso: (date.fromisoformat(iso) - date(1957, 1, 1)).days  # noqa: E731
    start = column("start", "<u2").cumsum()
    assert names["names"].split("\n") == [o["name"] for o in order] and pack["objects"] == len(order)
    assert start.tolist() == [days(o["start_date"]) for o in order]
    assert column("lasted", "<u2").tolist() == [max(1, days(o["end_date"]) - days(o["start_date"])) if o["fate"] == "down" else 0 for o in order]
    assert column("first_km", "<u2").tolist() == [round(o["first_km"] or 0) for o in order]
    assert column("eccentricity", "u1").tolist() == [round((o["eccentricity"] or 0) * 250) for o in order]
    flags = column("flags", "u1")
    assert (flags & 3).tolist() == [["satellite", "rocket", "part", "debris"].index(o["kind"]) for o in order]
    assert (flags >> 2 & 3).tolist() == [["up", "down", "lost", "left"].index(o["fate"]) for o in order]
    assert column("event", "u1").sum() == 120
