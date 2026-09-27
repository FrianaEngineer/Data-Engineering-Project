from pathlib import Path
import csv
import getpass
import mysql.connector

csv_folder = Path(__file__).resolve().parent / "data" / "bronze"

connection = mysql.connector.connect(
    host="127.0.0.1",
    user="root",
    password=getpass.getpass("MySQL password: "),
    database="de_practice",
)
cursor = connection.cursor()

for name in ("patients", "admissions", "facilities"):
    with (csv_folder / f"{name}.csv").open(newline="") as file:
        reader = csv.DictReader(file)
        columns = reader.fieldnames
        rows = list(reader)

    # Refresh only this practice table from its CSV.
    cursor.execute(f"DROP TABLE IF EXISTS `{name}`")
    definitions = ", ".join(f"`{column}` TEXT" for column in columns)
    cursor.execute(f"CREATE TABLE `{name}` ({definitions})")

    placeholders = ", ".join(["%s"] * len(columns))
    column_names = ", ".join(f"`{column}`" for column in columns)
    values = [tuple(row[column] for column in columns) for row in rows]
    cursor.executemany(
        f"INSERT INTO `{name}` ({column_names}) VALUES ({placeholders})",
        values,
    )
    print(f"Loaded {len(rows)} rows into {name}")

connection.commit()
cursor.close()
connection.close()