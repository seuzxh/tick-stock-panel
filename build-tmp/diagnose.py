import json
import sqlite3
import sys

connection = sqlite3.connect(sys.argv[1])
tables = [row[0] for row in connection.execute("select name from sqlite_master where type='table'")]
print("TABLES", tables)
for table in tables:
    columns = [column[1] for column in connection.execute(f"pragma table_info({table})")]
    print("TABLE", table, columns)
    for row in connection.execute(f"select * from {table} limit 4"):
        print("ROW")
        for name, value in zip(columns, row):
            text = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
            print("  FIELD", name, "=", text[:5000])
