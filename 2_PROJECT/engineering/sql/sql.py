# Run the queries in a .sql file against the CSVs in data/bronze/ (no database server needed).
# Usage:  python run_sql.py engineering/sql/quality_and_gold.sql
import sys
import duckdb

sql_file = sys.argv[1]
con = duckdb.connect()

# make each bronze CSV available as a table with the same name
for table in ["patients", "facilities", "admissions"]:
    con.execute(f"CREATE VIEW {table} AS SELECT * FROM read_csv_auto('data/bronze/{table}.csv', all_varchar=true)")

queries = [q for q in open(sql_file).read().split(";") if "SELECT" in q.upper()]
for number, query in enumerate(queries, start=1):
    print(f"--- Query {number} ---")
    print(con.sql(query))

