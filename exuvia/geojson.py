"""RFC 7946 GeoJSON support for node outputs, SQL queries, and exports.

Tables with a native DuckDB ``GEOMETRY`` (GeoArrow WKB) column, a GeoJSON
``geometry``/``geom``/``geojson`` text or JSON column, or numeric ``lon``/``lat``
coordinate columns can be streamed directly as an ``application/geo+json``
``FeatureCollection`` (for MapLibre GL, Leaflet, deck.gl, QGIS, and other map
clients) without requiring DuckDB's ``spatial`` extension on the read path.
"""

from __future__ import annotations

import json
import math
import struct
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from .arrowstream import ArrowStream

MEDIA_TYPE = "application/geo+json"

_GEOJSON_GEOMETRY_TYPES = frozenset({
    "Point",
    "MultiPoint",
    "LineString",
    "MultiLineString",
    "Polygon",
    "MultiPolygon",
    "GeometryCollection",
})

_GEOJSON_COL_NAMES = ("geometry", "geom", "geojson", "wkb_geometry", "the_geom")

_LON_LAT_PAIRS = (
    ("lon", "lat"),
    ("lng", "lat"),
    ("longitude", "latitude"),
    ("long", "lat"),
    ("x", "y"),
)


class GeoJSONError(ValueError):
    """A result that cannot be written as GeoJSON (no geometry column, bad WKB)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def wants_geojson(accept: str | None) -> bool:
    """Whether an ``Accept`` header asks for RFC 7946 GeoJSON."""
    return MEDIA_TYPE in (accept or "").lower()


def is_geometry_type(type_name: str | None) -> bool:
    """Whether a DuckDB type string names a ``GEOMETRY`` column (with or without CRS)."""
    return bool(type_name) and str(type_name).strip().upper().startswith("GEOMETRY")


def is_geojson_object(value: Any) -> bool:
    """Whether ``value`` is a GeoJSON FeatureCollection, Feature, or Geometry dict."""
    if not isinstance(value, dict):
        return False
    kind = value.get("type")
    if kind == "FeatureCollection":
        return isinstance(value.get("features"), list)
    if kind == "Feature":
        return "geometry" in value
    return kind in _GEOJSON_GEOMETRY_TYPES


def parse_geojson_value(value: Any) -> dict[str, Any] | None:
    """Turn a GeoJSON geometry dict or JSON text value into a GeoJSON geometry
    dict (unwrapping a ``Feature`` if present), or ``None`` for SQL NULL."""
    if value is None:
        return None
    obj = value
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if not raw:
            return None
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return wkb_to_geojson(raw)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as e:
            raise GeoJSONError(f"invalid GeoJSON geometry string: {e}") from e
    if not isinstance(obj, dict):
        raise GeoJSONError(f"geometry value must be a GeoJSON object, got {type(obj).__name__}")
    kind = obj.get("type")
    if kind == "Feature":
        geom = obj.get("geometry")
        if geom is None:
            return None
        if isinstance(geom, dict) and geom.get("type") in _GEOJSON_GEOMETRY_TYPES:
            return geom
        raise GeoJSONError("GeoJSON Feature has invalid geometry")
    if kind in _GEOJSON_GEOMETRY_TYPES:
        return obj
    raise GeoJSONError(f"unsupported GeoJSON geometry type {kind!r}")


# -- Pure-Python ISO WKB / PostGIS EWKB decoder ------------------------------

_EWKB_Z = 0x80000000
_EWKB_M = 0x40000000
_EWKB_SRID = 0x20000000


def _read_coords(buf: memoryview, pos: int, endian: str, count: int, dims: int, has_z: bool) -> tuple[list[list[float]], int]:
    stride = 8 * dims
    end = pos + count * stride
    if end > len(buf):
        raise GeoJSONError("truncated WKB coordinate sequence")
    fmt = f"{endian}{count * dims}d"
    vals = struct.unpack_from(fmt, buf, pos)
    coords: list[list[float]] = []
    if dims == 2:
        for i in range(0, len(vals), 2):
            x, y = vals[i], vals[i + 1]
            if not (math.isnan(x) or math.isnan(y)):
                coords.append([x, y])
    elif has_z:
        for i in range(0, len(vals), dims):
            x, y, z = vals[i], vals[i + 1], vals[i + 2]
            if not (math.isnan(x) or math.isnan(y)):
                coords.append([x, y] if math.isnan(z) else [x, y, z])
    else:
        # XYM: GeoJSON (RFC 7946) carries lon/lat (and optional elevation Z), not M.
        for i in range(0, len(vals), dims):
            x, y = vals[i], vals[i + 1]
            if not (math.isnan(x) or math.isnan(y)):
                coords.append([x, y])
    return coords, end


def _decode_wkb(buf: memoryview, pos: int) -> tuple[dict[str, Any], int]:
    if pos + 5 > len(buf):
        raise GeoJSONError("truncated WKB header")
    order = buf[pos]
    pos += 1
    if order == 1:
        endian = "<"
    elif order == 0:
        endian = ">"
    else:
        raise GeoJSONError(f"invalid WKB byte order {order!r}")
    (raw_type,) = struct.unpack_from(f"{endian}I", buf, pos)
    pos += 4

    has_srid = bool(raw_type & _EWKB_SRID)
    has_z = bool(raw_type & _EWKB_Z)
    has_m = bool(raw_type & _EWKB_M)
    gtype = raw_type & 0x1FFFFFFF
    if gtype >= 3000:
        gtype -= 3000
        has_z = has_m = True
    elif gtype >= 2000:
        gtype -= 2000
        has_m = True
    elif gtype >= 1000:
        gtype -= 1000
        has_z = True

    if has_srid:
        if pos + 4 > len(buf):
            raise GeoJSONError("truncated EWKB SRID")
        pos += 4

    dims = 2 + (1 if has_z else 0) + (1 if has_m else 0)

    if gtype == 1:  # Point
        pts, pos = _read_coords(buf, pos, endian, 1, dims, has_z)
        return {"type": "Point", "coordinates": pts[0] if pts else []}, pos

    if gtype == 2:  # LineString
        if pos + 4 > len(buf):
            raise GeoJSONError("truncated WKB LineString")
        (n,) = struct.unpack_from(f"{endian}I", buf, pos)
        pos += 4
        coords, pos = _read_coords(buf, pos, endian, n, dims, has_z)
        return {"type": "LineString", "coordinates": coords}, pos

    if gtype == 3:  # Polygon
        if pos + 4 > len(buf):
            raise GeoJSONError("truncated WKB Polygon")
        (n_rings,) = struct.unpack_from(f"{endian}I", buf, pos)
        pos += 4
        rings: list[list[list[float]]] = []
        for _ in range(n_rings):
            if pos + 4 > len(buf):
                raise GeoJSONError("truncated WKB Polygon ring")
            (n,) = struct.unpack_from(f"{endian}I", buf, pos)
            pos += 4
            ring, pos = _read_coords(buf, pos, endian, n, dims, has_z)
            rings.append(ring)
        return {"type": "Polygon", "coordinates": rings}, pos

    if gtype in (4, 5, 6, 7):  # Multi* / GeometryCollection
        if pos + 4 > len(buf):
            raise GeoJSONError("truncated WKB collection")
        (n_geoms,) = struct.unpack_from(f"{endian}I", buf, pos)
        pos += 4
        children: list[dict[str, Any]] = []
        for _ in range(n_geoms):
            child, pos = _decode_wkb(buf, pos)
            children.append(child)
        if gtype == 4:
            return {"type": "MultiPoint", "coordinates": [c["coordinates"] for c in children if c.get("coordinates")]}, pos
        if gtype == 5:
            return {"type": "MultiLineString", "coordinates": [c["coordinates"] for c in children]}, pos
        if gtype == 6:
            return {"type": "MultiPolygon", "coordinates": [c["coordinates"] for c in children]}, pos
        return {"type": "GeometryCollection", "geometries": children}, pos

    raise GeoJSONError(f"unsupported WKB geometry type {gtype}")


def wkb_to_geojson(data: bytes | bytearray | memoryview | None) -> dict[str, Any] | None:
    """Decode ISO WKB or PostGIS EWKB bytes into a GeoJSON geometry dict."""
    if data is None:
        return None
    buf = memoryview(data)
    if not len(buf):
        return None
    geom, _ = _decode_wkb(buf, 0)
    return geom


# -- Geometry column detection & streaming FeatureCollection -----------------

def _is_numeric_arrow(arrow_type: Any) -> bool:
    import pyarrow as pa

    if pa.types.is_dictionary(arrow_type):
        return _is_numeric_arrow(arrow_type.value_type)
    return (
        pa.types.is_floating(arrow_type)
        or pa.types.is_integer(arrow_type)
        or pa.types.is_decimal(arrow_type)
    )


def _is_geoarrow_field(field: Any) -> bool:
    meta = field.metadata or {}
    ext = meta.get(b"ARROW:extension:name")
    return ext in (b"geoarrow.wkb", b"ogc.wkb")


def _is_text_or_binary_arrow(arrow_type: Any) -> bool:
    import pyarrow as pa

    if pa.types.is_dictionary(arrow_type):
        return _is_text_or_binary_arrow(arrow_type.value_type)
    return (
        pa.types.is_string(arrow_type)
        or pa.types.is_large_string(arrow_type)
        or pa.types.is_binary(arrow_type)
        or pa.types.is_large_binary(arrow_type)
    )


def _stream_columns(schema: Any) -> list[dict[str, str]]:
    raw = (schema.metadata or {}).get(b"exuvia")
    if raw:
        try:
            meta = json.loads(raw)
            cols = meta.get("columns")
            if isinstance(cols, list):
                return cols
        except (ValueError, TypeError):
            pass
    return [{"name": f.name, "type": str(f.type)} for f in schema]


def detect_geometry(schema: Any, geometry_col: str | None = None) -> tuple[str, Any]:
    """Find how rows in ``schema`` (a pyarrow Schema from ``ArrowStream``) carry
    geometry:

    - ``("wkb", idx)``: a native DuckDB ``GEOMETRY`` / ``geoarrow.wkb`` column.
    - ``("geojson", idx)``: a text/JSON column holding GeoJSON geometry strings.
    - ``("lonlat", (lon_idx, lat_idx))``: a numeric longitude/latitude column pair.

    Raises ``GeoJSONError`` when no usable geometry column exists.
    """
    fields = list(schema)
    cols = _stream_columns(schema)
    if len(cols) != len(fields):
        cols = [{"name": f.name, "type": str(f.type)} for f in fields]

    def col_mode(idx: int) -> str:
        if _is_geoarrow_field(fields[idx]) or is_geometry_type(cols[idx].get("type")):
            return "wkb"
        return "geojson"

    if geometry_col is not None:
        want = geometry_col.strip()
        for i, f in enumerate(fields):
            if f.name == want:
                return col_mode(i), i
        want_l = want.lower()
        for i, f in enumerate(fields):
            if f.name.lower() == want_l:
                return col_mode(i), i
        names = ", ".join(f.name for f in fields) or "(no columns)"
        raise GeoJSONError(f"no geometry column {want!r} in result (columns: {names})")

    # 1. Native GEOMETRY / GeoArrow WKB column.
    for i, f in enumerate(fields):
        if _is_geoarrow_field(f) or is_geometry_type(cols[i].get("type")):
            return "wkb", i

    # 2. Named GeoJSON column (geometry, geom, geojson, wkb_geometry, the_geom).
    by_lower: dict[str, int] = {}
    for i, f in enumerate(fields):
        by_lower.setdefault(f.name.lower(), i)
    for name in _GEOJSON_COL_NAMES:
        idx = by_lower.get(name)
        if idx is not None and _is_text_or_binary_arrow(fields[idx].type):
            return "geojson", idx

    # 3. Numeric lon/lat coordinate pair.
    for lon_name, lat_name in _LON_LAT_PAIRS:
        lon_i, lat_i = by_lower.get(lon_name), by_lower.get(lat_name)
        if lon_i is not None and lat_i is not None:
            if _is_numeric_arrow(fields[lon_i].type) and _is_numeric_arrow(fields[lat_i].type):
                return "lonlat", (lon_i, lat_i)

    raise GeoJSONError(
        "result has no geometry column for GeoJSON: include a GEOMETRY column, "
        "a GeoJSON geometry/geom/geojson column, or numeric lon/lat columns "
        "(or pass ?geometry=<column>)"
    )


def _clean_prop(v: Any) -> Any:
    if v is None or isinstance(v, (str, bool, int)):
        return v
    if isinstance(v, float):
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    if isinstance(v, timedelta):
        return v.total_seconds()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    if isinstance(v, dict):
        return {str(k): _clean_prop(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean_prop(x) for x in v]
    if type(v).__name__ == "MonthDayNano":
        months, days, ns = v.months, v.days, v.nanoseconds
        parts = [f"{n} {u}{'' if abs(n) == 1 else 's'}" for n, u in ((months, "month"), (days, "day")) if n]
        if ns or not parts:
            sign = "-" if ns < 0 else ""
            secs, frac = divmod(abs(ns), 1_000_000_000)
            clock = f"{sign}{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}"
            parts.append(clock + (f".{frac:09d}".rstrip("0") if frac else ""))
        return " ".join(parts)
    return str(v)


def _float_coord(v: Any) -> float | None:
    if v is None:
        return None
    f = float(v)
    return None if math.isnan(f) or math.isinf(f) else f


class GeoJSONStream:
    """Stream an ``ArrowStream`` as an RFC 7946 GeoJSON ``FeatureCollection``.

    Geometry column detection runs on construction so a result with no geometry
    fails with ``GeoJSONError`` (HTTP 400) before any response bytes are sent,
    closing the underlying Arrow stream on error.
    """

    def __init__(self, stream: "ArrowStream", geometry_col: str | None = None):
        self._stream = stream
        try:
            self.mode, self.target = detect_geometry(stream.schema, geometry_col=geometry_col)
        except BaseException:
            stream._close_owner()
            raise
        self._names = [f.name for f in stream.schema]
        self._geom_cols = {
            i
            for i, f in enumerate(stream.schema)
            if _is_geoarrow_field(f) or is_geometry_type(_stream_columns(stream.schema)[i].get("type"))
        }

    def __iter__(self) -> Iterator[bytes]:
        yield b'{"type":"FeatureCollection","features":['
        first = True
        mode, target, names = self.mode, self.target, self._names
        geom_cols = self._geom_cols
        for batch in self._stream.batches():
            cols = [col.to_pylist() for col in batch.columns]
            n_rows = batch.num_rows
            out: list[str] = []
            for r in range(n_rows):
                if mode == "wkb":
                    geom = wkb_to_geojson(cols[target][r])
                    skip = target
                elif mode == "geojson":
                    geom = parse_geojson_value(cols[target][r])
                    skip = target
                else:
                    lon_i, lat_i = target
                    lon = _float_coord(cols[lon_i][r])
                    lat = _float_coord(cols[lat_i][r])
                    geom = {"type": "Point", "coordinates": [lon, lat]} if lon is not None and lat is not None else None
                    skip = -1

                props: dict[str, Any] = {}
                for c, name in enumerate(names):
                    if c == skip:
                        continue
                    v = cols[c][r]
                    if c in geom_cols and isinstance(v, (bytes, bytearray, memoryview)):
                        props[name] = wkb_to_geojson(v)
                    else:
                        props[name] = _clean_prop(v)

                feat = {"type": "Feature", "geometry": geom, "properties": props}
                prefix = "" if first else ","
                out.append(prefix + json.dumps(feat, ensure_ascii=False, allow_nan=False, separators=(",", ":"), default=str))
                first = False
            if out:
                yield "".join(out).encode("utf-8")
        yield b"]}\n"
