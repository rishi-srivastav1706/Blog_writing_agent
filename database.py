
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "blog_agent.db"


def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def initialize_database():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS threads (
                thread_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                message_id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (thread_id)
                    REFERENCES threads(thread_id)
                    ON DELETE CASCADE
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS uploads (
                upload_id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                file_path TEXT NOT NULL,
                uploaded_at TEXT NOT NULL,
                FOREIGN KEY (thread_id)
                    REFERENCES threads(thread_id)
                    ON DELETE CASCADE
            )
        """)

        conn.commit()


def create_thread(title="New Blog"):
    thread_id = str(uuid.uuid4())
    now = datetime.now().isoformat(timespec="seconds")

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO threads (thread_id, title, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (thread_id, title, now, now)
        )

    return thread_id


def update_thread_title(thread_id, title):
    now = datetime.now().isoformat(timespec="seconds")

    with get_connection() as conn:
        conn.execute(
            """
            UPDATE threads
            SET title = ?, updated_at = ?
            WHERE thread_id = ?
            """,
            (title, now, thread_id)
        )


def add_message(thread_id, role, content):
    now = datetime.now().isoformat(timespec="seconds")

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO messages (thread_id, role, content, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (thread_id, role, content, now)
        )

        conn.execute(
            """
            UPDATE threads
            SET updated_at = ?
            WHERE thread_id = ?
            """,
            (now, thread_id)
        )


def get_all_threads():
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT thread_id, title, created_at, updated_at
            FROM threads
            ORDER BY updated_at DESC
            """
        ).fetchall()

    return [dict(row) for row in rows]


def get_messages(thread_id):
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT role, content, created_at
            FROM messages
            WHERE thread_id = ?
            ORDER BY message_id ASC
            """,
            (thread_id,)
        ).fetchall()

    return [dict(row) for row in rows]


def delete_thread(thread_id):
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM threads WHERE thread_id = ?",
            (thread_id,)
        )

def add_upload(thread_id, filename, file_path):
    now = datetime.now().isoformat(timespec="seconds")

    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO uploads
            (thread_id, filename, file_path, uploaded_at)
            VALUES (?, ?, ?, ?)
            """,
            (thread_id, filename, str(file_path), now)
        )


def get_thread_uploads(thread_id):
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT upload_id, filename, file_path, uploaded_at
            FROM uploads
            WHERE thread_id = ?
            ORDER BY upload_id ASC
            """,
            (thread_id,)
        ).fetchall()

    return [dict(row) for row in rows]


initialize_database()

