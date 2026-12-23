SELECT place, time, mag, depth_km, longitude, latitude, url, type
FROM weekly_earthquakes
WHERE mag >= 5.0
ORDER BY mag DESC
