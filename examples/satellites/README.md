# Everything since Sputnik

The sky filling up: the Earth from space, with a dot for every tracked object in orbit from Sputnik to today. Nine SQL and Python nodes and one React view, with no credentials to set up.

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

- **Every dot is one object** on an orbit with its real height, shape and lean, flying at its real speed, five minutes to the second. Satellites are blue, rockets and loose parts gray, debris orange. New ones flash, and what comes down burns.
- **Scrolling moves time forward**, one thing to a chapter: Sputnik alone, the first explosion in 1961, the ring at 35,786 km, a sky that is mostly junk by 2000, the missile test of 2007 and Starlink. Then the camera lands, and the same years pass over your head.
- **The timeline along the foot** has how many were in orbit all along. Its circles go to the chapters.
- **The day you were born** shows what was in orbit on any date, and plays it from there to today.
- **Explore the sky** turns the Earth, moves through the years or plays them, narrows the dots down to a kind, a family, a country or a breakup, and finds an object by name. The address keeps what is shown (`#show=fleet:Starlink`), so it can be linked to.

The numbers in the text come from the data on load.

### Its pictures and its typeface are files

The view's folder holds them next to its code, and the code imports them:

```tsx
import day from "./day.webp"; // the address of the picture
```

`tools/pictures.py` makes the pictures of the Earth and the Milky Way, and `tools/fonts.py` the typeface. What they make is committed, so you only run them to change something.

### What is measured, and what is drawn in

The catalog has two orbits for an object: the first one recorded and, if it is still up, the latest.

- Dates, heights, and the shape and lean of an orbit are in the data. Which way the orbit faces, and where on it the object is, are not: they are made up, the same for everything that went up together. So a dot shows how crowded a height is, not where to point a telescope.
- What happened between the two orbits is drawn in, and so are the way down and the drift of the pieces after a breakup.
- An object that came down is drawn at the height where it was first recorded. For a Starlink satellite that is about 300 km, lower than where it worked.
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

The pictures are NASA's: the Blue Marble (day), the Black Marble (city lights, 2016) and [Deep Star Maps 2020](https://svs.gsfc.nasa.gov/4851/) (the Milky Way, from Gaia data: ESA/Gaia/DPAC). The typeface is Jost, under the SIL Open Font License 1.1.
