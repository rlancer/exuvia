# Everything since Sputnik

Every object tracked in orbit since 1957, drawn as a line at its real height. Nine SQL and Python nodes and one React view, with no credentials to set up.

> **Live demo:** **[exuvia.run/demos/satellites/](https://exuvia.run/demos/satellites/)**, built and refreshed every Monday on GitHub Actions with `exuvia publish-view` and served as static files with no backend ([how it works](https://exuvia.run/docs/deploy-free/)).

## Run it

From a checkout of the `exuvia` repository:

```bash
uvx exuvia run examples/satellites
uvx exuvia serve examples/satellites
```

Then open [http://127.0.0.1:7420](http://127.0.0.1:7420) and **Views → Everything since Sputnik**.

| Stage | Node | Kind | What it does |
|---|---|---|---|
| **Public data** | `first_seen` | SQL | Every object as it was first recorded: its name, what it came off, its first orbit. |
| | `latest` | SQL | What became of it, and its latest orbit if it is still up. |
| **What went up, and what came down** | `objects` | SQL | Both of them as one clean row per object, with real dates. |
| | `population` | SQL | How many were in orbit in each month, by kind. |
| | `breakups` | SQL | The satellites and rockets that left 100 pieces or more. |
| | `countries` | SQL | How many satellites each country or organization has launched. |
| | `fleets` | SQL | The biggest families of satellites: Starlink, Kosmos, OneWeb and others. |
| | `sky_pack`, `name_pack` | Python | All of it packed into two small rows for the view. |

## The view

`views/since_sputnik` is React and WebGL2 written for the view, with no npm packages, so it also runs in the workbench's sandbox with no network.

- **Height is the chart.** Time runs to the right and every step up is a multiple, so the crowded lowest 2,000 km has room. The blue along the bottom is the air.
- **The story** scrolls from Sputnik's three months to the oldest satellite still up, the 35,786 km belt, two breakups that left thousands of pieces, and Starlink. Then it shows the same objects to scale, around the Earth.
- **The day you were born** shows what was in orbit on any date, and how much of it still is.
- **Explore the chart** narrows it down to a kind, a family, a country or a breakup, and finds an object by name. Zoom with the wheel, a pinch or `+` and `−`, and drag or use the arrow keys to move. The address keeps what is shown (`#show=fleet:Starlink`), so it can be linked to.

The numbers in the text come from the data on load.

`font.css` is made by `tools/fonts.py` and committed.

### What is measured, and what is drawn in

The catalog has two orbits for an object: the first one recorded and, if it is still up, the latest. A line's height is the average of the orbit's lowest and highest point.

- What happened between the two is drawn in, and so is the way down. Only the day an object came down is in the data.
- An object that came down is drawn at the height where it was first recorded. For a Starlink satellite that is about 300 km, lower than where it worked.
- In the picture to scale, heights and speeds are real, but where an object sits on its circle is made up.
- "In orbit" leaves out the objects nobody has tracked lately (`fate` is `lost`) and those that went to the Sun, the Moon or a planet (`left`).

## A catalog of its own

The data is not in a bundled catalog. [`catalogs/gcat.json`](catalogs/gcat.json) describes four public files, which is all it takes for them to appear in **Data → Public data** and for any SQL node to attach them. Their header is on a line that starts with `#`, so the catalog reads each line whole and the node splits it:

```sql
-- attach: gcat = gcat
select string_split(column0, chr(9)) as f from gcat.lines.satcat where column0 not like '#%'
```

## The data

[GCAT](https://planet4589.org/space/gcat), the General Catalog of Artificial Space Objects, by Jonathan McDowell, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Credit it if you publish something made with it. It is updated every few weeks.

The project keeps the objects that have a number in the U.S. satellite catalog or are waiting for one: about 10 cm across or larger, and big enough to be tracked. There are many more that are too small.
