import { useEffect, useMemo, useRef, useState } from "react";
import type { Climate, Country } from "./data";
import { countryAt, mean, nearestStations, outlines, placeName, seriesAt, stationName } from "./data";
import type { Engine, Scene } from "./engine";
import { toVec } from "./engine";
import { heatCss, heatText } from "./ramp";
import type { Units } from "./units";

export type Layer = "heat" | "stations" | "rings" | "spiral";
const LAYERS: { key: Layer; label: string; scene: Partial<Scene> }[] = [
  { key: "heat", label: "Heat", scene: { heat: 1.1, ember: 0.8, stations: 0, spike: 0, ring: 0, stand: 0 } },
  { key: "stations", label: "Stations", scene: { heat: 0.18, ember: 0, stations: 1, spike: 1, ring: 0, stand: 0 } },
  { key: "rings", label: "Rings", scene: { heat: 1, ember: 0.4, stations: 0, spike: 0, ring: 1, stand: 0 } },
  { key: "spiral", label: "Spiral", scene: { heat: 1, ember: 0.4, stations: 0, spike: 0, ring: 1, stand: 1 } },
];

export interface Place {
  lon: number;
  lat: number;
}

function Bars({ values, first, units }: { values: number[]; first: number; units: Units }) {
  const [at, setAt] = useState<number | null>(null);
  const top = Math.max(1, ...values);
  const low = Math.min(-0.5, ...values);
  const H = 96;
  const y = (v: number) => ((top - v) / (top - low)) * H;
  const shown = at ?? values.length - 1;
  return (
    <figure className="bars">
      <svg
        viewBox={`0 0 ${values.length} ${H}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={`Yearly temperature here from ${first} to ${first + values.length - 1}, from ${units.change(Math.min(...values))} to ${units.change(Math.max(...values))}`}
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect();
          setAt(Math.max(0, Math.min(values.length - 1, Math.floor(((e.clientX - box.left) / box.width) * values.length))));
        }}
        onPointerLeave={() => setAt(null)}
      >
        {values.map((v, i) => (
          <rect key={i} x={i} width={0.86} y={Math.min(y(v), y(0))} height={Math.max(0.7, Math.abs(y(v) - y(0)))} fill={heatCss(v, 0.06)} opacity={at == null || at === i ? 1 : 0.45} />
        ))}
        <line x1={0} x2={values.length} y1={y(0)} y2={y(0)} stroke="currentColor" strokeWidth={0.6} opacity={0.5} />
      </svg>
      <figcaption>
        <span>{first}</span>
        <b>
          {first + shown}: {units.change(values[shown])}
        </b>
        <span>{first + values.length - 1}</span>
      </figcaption>
    </figure>
  );
}

function PlaceCard({ place, climate, units, country, onClose }: { place: Place; climate: Climate; units: Units; country: Country | null; onClose: () => void }) {
  const series = useMemo(() => seriesAt(climate, place.lon, place.lat), [climate, place]);
  const near = useMemo(() => nearestStations(climate, place.lon, place.lat), [climate, place]);
  const now = mean(series, series.length - 10);
  const world = mean(climate.yearly, climate.years - 10);
  const ratio = now / world;
  const hottest = series.indexOf(Math.max(...series)) + climate.firstYear;
  return (
    <aside className="card" aria-live="polite">
      <button className="close" onClick={onClose} aria-label="Close this place">
        ×
      </button>
      <h3>{country?.country ?? "Open water"}</h3>
      <p className="quiet">{placeName(place.lat, place.lon)}, and the 5° cell around it</p>
      <p className="figure" style={{ color: heatText(now) }}>
        {units.change(now)}
      </p>
      <p>
        the last ten years against 1850–1900
        {now <= 0.05 ? ", one of the few places that has not warmed." : ratio >= 1.15 ? `, ${ratio.toFixed(1)} times the planet’s rise.` : ratio <= 0.85 ? `, ${Math.round(ratio * 100)}% of the planet’s rise.` : ", about the same as the planet as a whole."}{" "}
        Its hottest year was {hottest}.
      </p>
      <Bars values={series} first={climate.firstYear} units={units} />
      {near.length > 0 && (
        <>
          <h4>Nearest long-running stations</h4>
          <ul>
            {near.map(({ row, km }) => (
              <li key={row.name + row.lat}>
                <span>
                  {stationName(row.name)} <i>{units.distance(km)}</i>
                </span>
                <b>{units.change(row.trend, 2)} a decade</b>
              </li>
            ))}
          </ul>
        </>
      )}
      {country?.avg_hot_days_35c != null && country.peak_tmax_c != null && (
        <p className="quiet">
          In {country.focus_year}, stations in {country.country} averaged {country.avg_hot_days_35c.toFixed(0)} {Math.round(country.avg_hot_days_35c) === 1 ? "day" : "days"} at {units.reading(35)} or more, and peaked at {units.reading(country.peak_tmax_c, 1)}.
        </p>
      )}
    </aside>
  );
}

export function Explore({
  engine,
  climate,
  units,
  countries,
  stage,
  start,
  onYear,
  playing,
  onPlay,
  onClose,
}: {
  engine: Engine;
  climate: Climate;
  units: Units;
  countries: Country[];
  stage: HTMLElement;
  start: Place | null;
  onYear: (year: number) => void;
  playing: boolean;
  onPlay: () => void;
  onClose: () => void;
}) {
  const [layer, setLayer] = useState<Layer>("heat");
  const [place, setPlace] = useState<Place | null>(start);
  const [tip, setTip] = useState<{ x: number; y: number; text: string } | null>(null);
  const [search, setSearch] = useState("");
  const pin = useRef<HTMLDivElement>(null);
  const placeRef = useRef(place);
  placeRef.current = place;
  const country = place ? countryAt(countries, place.lon, place.lat) : null;

  const goTo = (p: Place, dist?: number) => {
    engine.spin = 0;
    engine.target.lon = p.lon;
    engine.target.lat = Math.max(-80, Math.min(80, p.lat));
    if (dist) engine.target.dist = dist;
    setPlace(p);
  };

  useEffect(() => {
    engine.spin = start ? 0 : 3;
    Object.assign(engine.target, { dist: 3.4, lat: 18, year: climate.lastYear, since: 0, fly: 0, dim: 1, lights: 1, day: 0.7 });
    if (start) goTo(start, 2.9);
    engine.setLine("borders", outlines(countries));
    return () => {
      for (const l of ["borders", "hover", "chosen"]) engine.setLine(l, null);
      engine.ringsFollow = true;
    };
  }, []);

  useEffect(() => {
    Object.assign(engine.target, LAYERS.find((l) => l.key === layer)!.scene);
    const far = layer === "rings" || layer === "spiral";
    engine.target.dist = far ? 6.2 : Math.min(engine.target.dist, 3.4);
    if (far) engine.target.lat = layer === "rings" ? 28 : 14;
    engine.ringsFollow = !far;
  }, [layer]);

  useEffect(() => {
    engine.setLine("chosen", country ? outlines([country]) : null);
    engine.setLine("hover", null);
    // Clear of the card: beside it on a wide screen, above it on a narrow one.
    const wide = stage.clientWidth > 820;
    engine.target.x = place && wide ? -0.14 : 0;
    engine.target.y = wide ? 0.06 : place ? 0.3 : 0.16;
    try {
      history.replaceState(null, "", place ? `#at=${place.lat.toFixed(1)},${place.lon.toFixed(1)}` : "#explore");
    } catch {
      /* the workbench's sandbox has no address to change */
    }
  }, [place]);

  // The marker rides on the globe between frames, so it is moved by hand and not by React.
  useEffect(() => {
    let raf = 0;
    const move = () => {
      raf = requestAnimationFrame(move);
      const p = placeRef.current;
      if (!pin.current) return;
      const at = p && engine.project(toVec(p.lon, p.lat, 1.003));
      pin.current.style.opacity = at?.visible ? "1" : "0";
      if (at) pin.current.style.transform = `translate(${at.x}px, ${at.y}px)`;
    };
    move();
    return () => cancelAnimationFrame(raf);
  }, [engine]);

  // Drag to turn, wheel or pinch to come closer, click for a place.
  useEffect(() => {
    const pointers = new Map<number, { x: number; y: number }>();
    let moved = 0;
    let pinch = 0;
    let hovered: Country | null = null;
    const zoom = (k: number) => {
      engine.target.dist = Math.max(1.45, Math.min(9, 1 + (engine.target.dist - 1) * k));
    };
    const down = (e: PointerEvent) => {
      if ((e.target as Element).closest("button, input, aside, a, select")) return;
      if (!pointers.size) moved = 0;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      stage.setPointerCapture(e.pointerId);
      setTip(null);
    };
    const move = (e: PointerEvent) => {
      const was = pointers.get(e.pointerId);
      if (!was) {
        if (e.pointerType !== "mouse" || (e.target as Element).closest("aside, .deck")) return;
        const at = engine.pick(e.clientX, e.clientY);
        const c = at && countryAt(countries, at.lon, at.lat);
        if (c !== hovered) engine.setLine("hover", c ? outlines([c]) : null);
        hovered = c;
        if (!at) return setTip(null);
        const v = mean(seriesAt(climate, at.lon, at.lat), climate.years - 10);
        setTip({ x: e.clientX, y: e.clientY, text: `${c?.country ?? "Open water"}  ${units.change(v)}` });
        return;
      }
      const dx = e.clientX - was.x;
      const dy = e.clientY - was.y;
      moved += Math.abs(dx) + Math.abs(dy);
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        if (pinch) zoom(pinch / d);
        pinch = d;
        return;
      }
      if (moved < 5) return;
      engine.spin = 0;
      const k = (57.3 / engine.radius) * Math.min(1, (engine.scene.dist - 1) / 1.6 + 0.25);
      // Write both, so the globe stays under the finger.
      for (const s of [engine.scene, engine.target]) {
        s.lon -= dx * k;
        s.lat = Math.max(-88, Math.min(88, s.lat + dy * k));
      }
    };
    const up = (e: PointerEvent) => {
      if (!pointers.delete(e.pointerId)) return;
      pinch = 0;
      if (moved < 6 && e.type === "pointerup") {
        const at = engine.pick(e.clientX, e.clientY);
        if (at) goTo(at);
      }
    };
    const wheel = (e: WheelEvent) => {
      if ((e.target as Element).closest("aside")) return;
      e.preventDefault();
      zoom(Math.exp(e.deltaY * 0.0012));
    };
    const leave = () => setTip(null);
    stage.addEventListener("pointerdown", down);
    stage.addEventListener("pointermove", move);
    stage.addEventListener("pointerup", up);
    stage.addEventListener("pointercancel", up);
    stage.addEventListener("pointerleave", leave);
    stage.addEventListener("wheel", wheel, { passive: false });
    return () => {
      stage.removeEventListener("pointerdown", down);
      stage.removeEventListener("pointermove", move);
      stage.removeEventListener("pointerup", up);
      stage.removeEventListener("pointercancel", up);
      stage.removeEventListener("pointerleave", leave);
      stage.removeEventListener("wheel", wheel);
    };
  }, [engine, stage, countries, climate, units]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const typing = (e.target as Element).closest?.("input:not([type=range]), select");
      if (e.key === "Escape") onClose();
      else if (typing) return;
      else if (e.key === " " && !(e.target as Element).closest?.("button")) {
        e.preventDefault();
        onPlay();
      } else if ((e.target as Element).closest?.("input")) return;
      else if (e.key === "ArrowLeft") onYear(Math.round(engine.target.year) - 1);
      else if (e.key === "ArrowRight") onYear(Math.round(engine.target.year) + 1);
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  }, [onClose, onPlay, onYear]);

  const find = (text: string) => {
    setSearch(text);
    const c = countries.find((k) => k.country.toLowerCase() === text.trim().toLowerCase());
    if (!c) return;
    goTo({ lon: c.lon, lat: c.lat }, 2.7);
    setSearch("");
  };

  return (
    <div className="explore">
      <div ref={pin} className="pin" />
      {tip && (
        <div className="tip" style={{ transform: `translate(${tip.x + 14}px, ${tip.y + 14}px)` }}>
          {tip.text}
        </div>
      )}
      <div className="deck">
        <div className="layers" role="group" aria-label="What to show">
          {LAYERS.map((l) => (
            <button key={l.key} aria-pressed={layer === l.key} onClick={() => setLayer(l.key)}>
              {l.label}
            </button>
          ))}
        </div>
        <button className="play" onClick={onPlay}>
          {playing ? "Pause" : "Play 1850 to now"}
        </button>
        <input list="countries" placeholder="Find a country" aria-label="Find a country" value={search} onChange={(e) => find(e.target.value)} />
        <datalist id="countries">
          {countries.map((c) => (
            <option key={c.iso_a3} value={c.country} />
          ))}
        </datalist>
      </div>
      {place ? (
        <PlaceCard place={place} climate={climate} units={units} country={country} onClose={() => setPlace(null)} />
      ) : (
        <p className="hint">Drag to turn, scroll to come closer, click anywhere for its history.</p>
      )}
    </div>
  );
}
