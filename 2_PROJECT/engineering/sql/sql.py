# Run the queries in a .sql file against the CSVs in data/bronze/ (no database server needed).
# Usage:  python engineering/sql/sql.py [path/to/file.sql]   (defaults to quality_and_gold.sql next to this script)
import sys
from pathlib import Path
import duckdb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sql_file = sys.argv[1] if len(sys.argv) > 1 else HERE / "quality_and_gold.sql"
con = duckdb.connect()

# make each bronze CSV available as a table with the same name
for table in ["patients", "facilities", "admissions"]:
    con.execute(f"CREATE VIEW {table} AS SELECT * FROM read_csv_auto('{ROOT / 'data/bronze' / table}.csv', all_varchar=true)")

queries = [q for q in open(sql_file).read().split(";") if "SELECT" in q.upper()]
for number, query in enumerate(queries, start=1):
    print(f"--- Query {number} ---")
    print(con.sql(query))

