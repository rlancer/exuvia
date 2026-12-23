-- attach: open = public_s3
SELECT
  NAME as name,
  CONTINENT as continent,
  ST_AsGeoJSON(geom) as geometry_json
FROM open.geo.world_countries
