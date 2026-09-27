-- Detect non-unique dimension keys before joining.
SELECT facility_id, COUNT(*) AS dimension_rows
FROM facilities GROUP BY facility_id HAVING COUNT(*) > 1;
-- Compare base and joined row counts; a 1:1 dimension join should not multiply admissions.
