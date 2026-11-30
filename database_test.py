import sqlite3

db_path = "home.db"

conn = sqlite3.connect(db_path)
cursor = conn.cursor()

cursor.execute("""
SELECT name
FROM sqlite_master
WHERE type='table'
ORDER BY name;
""")

tables = cursor.fetchall()

print("Tables:")
for table in tables:
    print(f" - {table[0]}")

cursor.execute("SELECT * FROM samples where device_id='ac_dnevna'")

for row in cursor.fetchall():
    print(row)


cursor.execute("PRAGMA table_info(samples)")

for col in cursor.fetchall():
    print(col)
conn.close()
