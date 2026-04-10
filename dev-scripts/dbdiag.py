import sqlite3
import os

DB_FILE = "weather.db"

try:
    # Check journal mode and locking
    conn = sqlite3.connect(DB_FILE)
    cur = conn.cursor()

    # Get current journal mode
    cur.execute("PRAGMA journal_mode;")
    journal_mode = cur.fetchone()[0]

    # Check file size
    size_bytes = os.path.getsize(DB_FILE)

    # Try a fast read with timeout
    try:
        cur.execute("PRAGMA busy_timeout = 500;")
        cur.execute("SELECT COUNT(*) FROM readings;")
        count = cur.fetchone()[0]
    except Exception as e:
        count = f"error: {e}"

    print(f"DB file: {DB_FILE}\nSize: {size_bytes} bytes\nJournal mode: {journal_mode}\nReadings count: {count}\n")
    conn.close()
except Exception as e:
    print(f"Startup error: {e}")