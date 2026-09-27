-- Detect non-unique dimension keys before joining.
SELECT facility_id, COUNT(*) AS dimension_rows
FROM facilities GROUP BY facility_id HAVING COUNT(*) > 1;
-- Compare base and joined row counts; a 1:1 dimension join should not multiply admissions.
-- Detect non-unique dimension keys before joining.
SELECT facility_id, COUNT(*) AS dimension_rows
FROM facilities GROUP BY facility_id HAVING COUNT(*) > 1;
-- Compare base and joined row counts; a 1:1 dimension join should not multiply admissions.-- Detect non-unique dimension keys before joining.
SELECT facility_id, COUNT(*) AS dimension_rows
FROM facilities GROUP BY facility_id HAVING COUNT(*) > 1;
-- Compare base and joined row counts; a 1:1 dimension join should not multiply admissions.-- Detect non-unique dimension keys before joining.
SELECT facility_id, COUNT(*) AS dimension_rows
FROM facilities GROUP BY facility_id HAVING COUNT(*) > 1;
-- Compare base and joined row counts; a 1:1 dimension join should not multiply admissions.
-- Detect non-unique dimension keys before joining.
SELECT facility_id, COUNT(*) AS dimension_rows
FROM facilities GROUP BY facility_id HAVING COUNT(*) > 1;
-- Compare base and joined row counts; a 1:1 dimension join should not multiply admissions.-- Detect non-unique dimension keys before joining.
SELECT facility_id, COUNT(*) AS dimension_rows
FROM facilities GROUP BY facility_id HAVING COUNT(*) > 1;
-- Compare base and joined row counts; a 1:1 dimension join should not multiply admissions.SELECT 2 + 2 AS answer;SELECT 2 + 2 AS answer;CREATE TABLE de_practice.facilities AS
SELECT 'F001' AS facility_id, 'North Public Medical Center' AS facility_name, 'RUN_D1' AS source_run_id
UNION ALL
SELECT 'F002', 'Central Public Medical Center', 'RUN_D1'
UNION ALL
SELECT 'F003', 'South Public Medical Center', 'RUN_D1';

SELECT facility_id, COUNT(*) AS dimension_rows
FROM de_practice.facilities
GROUP BY facility_id
HAVING COUNT(*) > 1;