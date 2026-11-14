import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "bot.db")

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            lang TEXT DEFAULT 'uz',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS corrections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            user_name TEXT,
            item_type TEXT,
            item_id INTEGER,
            item_title TEXT,
            correction_text TEXT,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.commit()
    conn.close()

def get_user_lang(user_id: int) -> str:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT lang FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else "uz"

def set_user_lang(user_id: int, lang: str, username: str = "", first_name: str = ""):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO users (user_id, username, first_name, lang)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET lang = excluded.lang, username = excluded.username, first_name = excluded.first_name
    """, (user_id, username, first_name, lang))
    conn.commit()
    conn.close()

def get_stats() -> dict:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM users")
    total_users = cur.fetchone()[0]

    cur.execute("SELECT lang, COUNT(*) FROM users GROUP BY lang")
    by_lang = dict(cur.fetchall())

    cur.execute("SELECT COUNT(*) FROM users WHERE date(created_at) = date('now')")
    today_users = cur.fetchone()[0]

    conn.close()
    return {
        "total": total_users,
        "by_lang": by_lang,
        "today": today_users
    }


def add_correction(user_id: int, user_name: str, item_type: str, item_id: int, item_title: str, text: str):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO corrections (user_id, user_name, item_type, item_id, item_title, correction_text)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (user_id, user_name, item_type, item_id, item_title, text))
    conn.commit()
    conn.close()

def get_corrections(limit: int = 15) -> list:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        SELECT id, user_id, user_name, item_type, item_id, item_title, correction_text, created_at
        FROM corrections ORDER BY id DESC LIMIT ?
    """, (limit,))
    rows = cur.fetchall()
    conn.close()
    return rows
