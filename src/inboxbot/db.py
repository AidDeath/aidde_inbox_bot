import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    tg_id      INTEGER PRIMARY KEY,
    username   TEXT,
    name       TEXT NOT NULL DEFAULT '',
    role       TEXT NOT NULL DEFAULT 'member',
    created_at INTEGER NOT NULL,
    last_seen  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,
    url         TEXT,
    url_hash    TEXT UNIQUE,
    domain      TEXT,
    title       TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    image_url   TEXT,
    file_id     TEXT,
    file_name   TEXT,
    status      TEXT NOT NULL DEFAULT 'inbox',
    starred     INTEGER NOT NULL DEFAULT 0,
    added_by    INTEGER NOT NULL,
    created_at  INTEGER NOT NULL,
    archived_at INTEGER,
    archived_by INTEGER,
    remind_at   INTEGER
);
CREATE INDEX IF NOT EXISTS items_status ON items(status, created_at);
CREATE INDEX IF NOT EXISTS items_remind ON items(remind_at);

CREATE TABLE IF NOT EXISTS reads (
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    read_at INTEGER NOT NULL,
    PRIMARY KEY (item_id, user_id)
);

CREATE TABLE IF NOT EXISTS views (
    user_id     INTEGER PRIMARY KEY,
    mode        TEXT NOT NULL,
    arg         TEXT NOT NULL DEFAULT '',
    pos         INTEGER NOT NULL DEFAULT 0,
    chat_id     INTEGER,
    card_msg_id INTEGER,
    aux_msg_id  INTEGER,
    edit_item   INTEGER
);

CREATE TABLE IF NOT EXISTS invites (
    token      TEXT PRIMARY KEY,
    created_by INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    used_by    INTEGER
);

CREATE TABLE IF NOT EXISTS item_files (
    id        INTEGER PRIMARY KEY,
    item_id   INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    position  INTEGER NOT NULL,
    kind      TEXT NOT NULL,
    file_id   TEXT NOT NULL,
    file_name TEXT
);
CREATE INDEX IF NOT EXISTS item_files_item ON item_files(item_id, position);

CREATE TABLE IF NOT EXISTS login_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    used_at    INTEGER
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    last_seen  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
    title, description, content, note,
    content='items', content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
    INSERT INTO items_fts(rowid, title, description, content, note)
    VALUES (new.id, new.title, new.description, new.content, new.note);
END;

CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
    INSERT INTO items_fts(items_fts, rowid, title, description, content, note)
    VALUES ('delete', old.id, old.title, old.description, old.content, old.note);
END;

CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE OF title, description, content, note ON items BEGIN
    INSERT INTO items_fts(items_fts, rowid, title, description, content, note)
    VALUES ('delete', old.id, old.title, old.description, old.content, old.note);
    INSERT INTO items_fts(rowid, title, description, content, note)
    VALUES (new.id, new.title, new.description, new.content, new.note);
END;
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA busy_timeout=5000')
    conn.executescript(SCHEMA)
    _ensure_columns(conn)
    return conn


MIGRATIONS = {
    'views': [
        ('aux_msg_id', 'INTEGER'),
        ('edit_item', 'INTEGER'),
        ('remind_item', 'INTEGER'),
        ('lock_item', 'INTEGER'),
        ('lock_mode', 'TEXT'),
    ],
    'items': [
        ('category', 'TEXT'),
        ('category_src', 'TEXT'),
        ('remind_src', 'TEXT'),
        ('remind_by', 'INTEGER'),
        ('password_hash', 'TEXT'),
        ('storage_path', 'TEXT'),
        ('read_at', 'INTEGER'),
    ],
}


def _ensure_columns(conn: sqlite3.Connection) -> None:
    # Миграция для баз, созданных до появления колонок.
    for table, columns in MIGRATIONS.items():
        have = {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}
        for name, decl in columns:
            if name not in have:
                conn.execute(f'ALTER TABLE {table} ADD COLUMN {name} {decl}')
    conn.execute('CREATE INDEX IF NOT EXISTS items_category ON items(category)')
    # Разблокировка больше не хранится: старые записи не нужны.
    conn.execute('DROP TABLE IF EXISTS unlocks')
    # Категория «Напоминания» убрана, её записи переезжают в «Планы».
    conn.execute("UPDATE items SET category='Планы', category_src='manual' WHERE category='Напоминания'")
