import json
import sqlite3
import sys

database = sys.argv[1]
connection = sqlite3.connect(database)
tables = [row[0] for row in connection.execute("select name from sqlite_master where type='table'")]
print("TABLES", tables)
for table in tables:
    columns = [column[1] for column in connection.execute(f"pragma table_info({table})")]
    print("TABLE", table, columns)
    for row in connection.execute(f"select * from {table} limit 4"):
        for name, value in zip(columns, row):
            if isinstance(value, (str, bytes)) and value:
                text = value.decode("utf-8", "replace") if isinstance(value, bytes) else value
                print("  FIELD", name)
                print(text[:6000])
