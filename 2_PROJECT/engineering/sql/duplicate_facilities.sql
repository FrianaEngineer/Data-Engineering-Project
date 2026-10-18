

SELECT facility_id, COUNT(*) AS n
FROM facilities
GROUP BY facility_id
HAVING COUNT(*) > 1;