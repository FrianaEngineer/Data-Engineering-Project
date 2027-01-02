# Run the queries in a .sql file against the CSVs in data/bronze/ (no database server needed).
# facilities.csv comes with the project; run_patient_tracking.py makes patients.csv and admissions.csv from the stored days.
# Usage:  uv run python 2_PROJECT/engineering/sql/run_sql_file.py [file.sql]   (default: temporal_labels.sql next to this script)
#   quality_and_gold.sql   rows that break a rule: 0 rows means it passes
#   temporal_labels.sql    30-day readmission label for each admission
import sys
from pathlib import Path
import duckdb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TABLES = ('patients', 'facilities', 'admissions')


def main():
    sql_file = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / 'temporal_labels.sql'
    if not sql_file.exists() and (HERE / sql_file.name).exists():      # just the name of a file next to this script
        sql_file = HERE / sql_file.name
    if not sql_file.exists():
        sys.exit(f'{sql_file} not found')
    missing = [f'{t}.csv' for t in TABLES if not (ROOT / 'data/bronze' / f'{t}.csv').exists()]
    if missing:
        sys.exit(f'{", ".join(missing)} not in 2_PROJECT/data/bronze yet. Add days in the app and run the pipeline first.')

    con = duckdb.connect()
    for table in TABLES:      # each bronze CSV as a table with the same name
        con.read_csv(str(ROOT / 'data/bronze' / f'{table}.csv'), all_varchar=True).create_view(table)
    queries = [q.query for q in duckdb.extract_statements(sql_file.read_text())]
    for number, query in enumerate(queries, start=1):
        print(f'--- Query {number} ---')
        print(con.sql(query))


if __name__ == '__main__':
    main()
