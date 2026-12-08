
from pathlib import Path
import sqlite3

database = Path("fixtures/notes.db")
database.parent.mkdir(exist_ok=True)
with sqlite3.connect(database) as connection:
    connection.executescript(
        "CREATE TABLE IF NOT EXISTS notes (title TEXT NOT NULL);"
        "DELETE FROM notes;"
    )
    connection.executemany(
        "INSERT INTO notes(title) VALUES (?)",
        [("读书记录",), ("项目清单",), ("周报",)],
    )
    count = connection.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
print(f"sample rows={count}")
