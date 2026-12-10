import re
import sqlite3
import time
from typing import Any

WORD = re.compile(r'\w+')

# Общая отметка «разобрано»: если включена, прочтение одним участником
# закрывает запись для всех. Значение задаётся при старте из настроек.
_shared_reads = False


def set_shared_reads(on: bool) -> None:
    global _shared_reads
    _shared_reads = bool(on)


def now() -> int:
    return int(time.time())


def fts_query(text: str) -> str | None:
    tokens = WORD.findall((text or '').lower())
    return ' '.join(f'"{t}"*' for t in tokens) or None


class Repo:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.c = conn

    def _row(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        row = self.c.execute(sql, args).fetchone()
        return dict(row) if row else None

    def _rows(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.c.execute(sql, args).fetchall()]

    def _scalar(self, sql: str, args: tuple = ()) -> Any:
        return self.c.execute(sql, args).fetchone()[0]

    # users

    def get_user(self, tg_id: int) -> dict[str, Any] | None:
        return self._row('SELECT * FROM users WHERE tg_id=?', (tg_id,))

    def list_users(self) -> list[dict[str, Any]]:
        return self._rows('SELECT * FROM users ORDER BY created_at')

    def user_name(self, tg_id: int) -> str:
        user = self.get_user(tg_id)
        return (user['name'] or user['username'] or '?') if user else '?'

    def add_user(self, tg_id: int, username: str | None, name: str) -> None:
        t = now()
        self.c.execute(
            'INSERT INTO users (tg_id, username, name, role, created_at, last_seen) VALUES (?,?,?,?,?,?) '
            'ON CONFLICT(tg_id) DO UPDATE SET username=excluded.username, name=excluded.name, last_seen=excluded.last_seen',
            (tg_id, username, name or str(tg_id), 'member', t, t),
        )

    def touch_user(self, tg_id: int, username: str | None, name: str) -> None:
        self.c.execute(
            'UPDATE users SET username=?, name=?, last_seen=? WHERE tg_id=?',
            (username, name or str(tg_id), now(), tg_id),
        )

    def ensure_owner(self, tg_id: int) -> None:
        t = now()
        self.c.execute(
            "INSERT OR IGNORE INTO users (tg_id, username, name, role, created_at, last_seen) VALUES (?,?,?,?,?,?)",
            (tg_id, None, '', 'owner', t, t),
        )
        self.c.execute("UPDATE users SET role='owner' WHERE tg_id=?", (tg_id,))

    def remove_user(self, tg_id: int) -> None:
        self.c.execute('DELETE FROM users WHERE tg_id=?', (tg_id,))
        self.c.execute('DELETE FROM views WHERE user_id=?', (tg_id,))

    # invites and meta

    def create_invite(self, token: str, by: int, expires_at: int) -> None:
        self.c.execute(
            'INSERT INTO invites (token, created_by, created_at, expires_at) VALUES (?,?,?,?)',
            (token, by, now(), expires_at),
        )

    def consume_invite(self, token: str, uid: int) -> bool:
        cur = self.c.execute(
            'UPDATE invites SET used_by=? WHERE token=? AND used_by IS NULL AND expires_at>?',
            (uid, token, now()),
        )
        return cur.rowcount == 1

    def create_login_token(self, token_hash: str, uid: int, ttl: int) -> None:
        t = now()
        self.c.execute(
            'INSERT INTO login_tokens (token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)',
            (token_hash, uid, t, t + ttl),
        )

    def consume_login_token(self, token_hash: str) -> int | None:
        row = self._row('SELECT * FROM login_tokens WHERE token_hash=?', (token_hash,))
        if row is None or row['used_at'] is not None or row['expires_at'] <= now():
            return None
        self.c.execute('UPDATE login_tokens SET used_at=? WHERE token_hash=?', (now(), token_hash))
        return int(row['user_id'])

    def create_session(self, token_hash: str, uid: int, ttl: int) -> None:
        t = now()
        self.c.execute(
            'INSERT INTO sessions (token_hash, user_id, created_at, expires_at, last_seen) VALUES (?,?,?,?,?)',
            (token_hash, uid, t, t + ttl, t),
        )

    def get_session(self, token_hash: str) -> dict[str, Any] | None:
        row = self._row('SELECT * FROM sessions WHERE token_hash=?', (token_hash,))
        if row is None or row['expires_at'] <= now():
            return None
        self.c.execute('UPDATE sessions SET last_seen=? WHERE token_hash=?', (now(), token_hash))
        return row

    def delete_session(self, token_hash: str) -> None:
        self.c.execute('DELETE FROM sessions WHERE token_hash=?', (token_hash,))

    def get_meta(self, key: str) -> str | None:
        row = self._row('SELECT value FROM meta WHERE key=?', (key,))
        return row['value'] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.c.execute('INSERT OR REPLACE INTO meta (key, value) VALUES (?,?)', (key, value))

    # items

    def add_item(self, **fields: Any) -> int:
        fields.setdefault('created_at', now())
        cols = ', '.join(fields)
        marks = ', '.join('?' for _ in fields)
        cur = self.c.execute(f'INSERT INTO items ({cols}) VALUES ({marks})', tuple(fields.values()))
        return cur.lastrowid

    def get_item(self, iid: int) -> dict[str, Any] | None:
        return self._row('SELECT * FROM items WHERE id=?', (iid,))

    def get_item_by_hash(self, url_hash: str) -> dict[str, Any] | None:
        return self._row('SELECT * FROM items WHERE url_hash=?', (url_hash,))

    def update_item(self, iid: int, **fields: Any) -> None:
        sets = ', '.join(f'{k}=?' for k in fields)
        self.c.execute(f'UPDATE items SET {sets} WHERE id=?', (*fields.values(), iid))

    def add_files(self, iid: int, files: list[dict[str, Any]]) -> None:
        for pos, f in enumerate(files):
            self.c.execute(
                'INSERT INTO item_files (item_id, position, kind, file_id, file_name) VALUES (?,?,?,?,?)',
                (iid, pos, f['kind'], f['file_id'], f.get('file_name')),
            )

    def list_files(self, iid: int) -> list[dict[str, Any]]:
        return self._rows('SELECT * FROM item_files WHERE item_id=? ORDER BY position', (iid,))

    def delete_item(self, iid: int) -> None:
        self.c.execute('DELETE FROM items WHERE id=?', (iid,))

    def set_category(self, iid: int, name: str | None, src: str | None) -> None:
        self.c.execute('UPDATE items SET category=?, category_src=? WHERE id=?', (name, src, iid))

    def labeled_items(self) -> list[dict[str, Any]]:
        return self._rows(
            "SELECT * FROM items WHERE category_src IN ('manual', 'hashtag') AND category IS NOT NULL"
        )

    def legacy_tag_pairs(self) -> list[tuple[int, str]] | None:
        if self._row("SELECT 1 FROM sqlite_master WHERE type='table' AND name='item_tags'") is None:
            return None
        rows = self.c.execute(
            'SELECT it.item_id, t.name FROM item_tags it JOIN tags t ON t.id=it.tag_id ORDER BY it.item_id'
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def drop_legacy_tags(self) -> None:
        self.c.execute('DROP TABLE IF EXISTS item_tags')
        self.c.execute('DROP TABLE IF EXISTS tags')

    def category_counts(self) -> list[dict[str, Any]]:
        return self._rows(
            'SELECT category AS name, COUNT(*) AS n FROM items WHERE category IS NOT NULL '
            'GROUP BY category ORDER BY n DESC, category'
        )

    def set_password(self, iid: int, stored: str) -> None:
        self.c.execute('UPDATE items SET password_hash=? WHERE id=?', (stored, iid))

    def clear_password(self, iid: int) -> None:
        self.c.execute('UPDATE items SET password_hash=NULL WHERE id=?', (iid,))

    def set_lock_input(self, uid: int, iid: int | None, mode: str | None) -> None:
        self.c.execute('UPDATE views SET lock_item=?, lock_mode=? WHERE user_id=?', (iid, mode, uid))

    def set_remind(self, iid: int, ts: int | None, src: str | None = None, by: int | None = None) -> None:
        if ts is None:
            self.c.execute('UPDATE items SET remind_at=NULL, remind_src=NULL, remind_by=NULL WHERE id=?', (iid,))
        else:
            self.c.execute('UPDATE items SET remind_at=?, remind_src=?, remind_by=? WHERE id=?', (ts, src, by, iid))

    def due_reminders(self, ts: int) -> list[dict[str, Any]]:
        return self._rows('SELECT * FROM items WHERE remind_at IS NOT NULL AND remind_at<=?', (ts,))

    def forgotten_item(self, before: int) -> dict[str, Any] | None:
        return self._row(
            "SELECT * FROM items WHERE status='inbox' AND created_at<? ORDER BY RANDOM() LIMIT 1", (before,)
        )

    def all_items(self) -> list[dict[str, Any]]:
        return self._rows('SELECT * FROM items ORDER BY id')

    # reads

    def is_read(self, iid: int, uid: int) -> bool:
        if _shared_reads:
            row = self._row('SELECT read_at FROM items WHERE id=?', (iid,))
            return bool(row and row['read_at'])
        return self._row('SELECT 1 FROM reads WHERE item_id=? AND user_id=?', (iid, uid)) is not None

    def set_read(self, iid: int, uid: int, on: bool) -> None:
        if _shared_reads:
            self.c.execute('UPDATE items SET read_at=? WHERE id=?', (now() if on else None, iid))
            return
        if on:
            self.c.execute('INSERT OR IGNORE INTO reads (item_id, user_id, read_at) VALUES (?,?,?)', (iid, uid, now()))
        else:
            self.c.execute('DELETE FROM reads WHERE item_id=? AND user_id=?', (iid, uid))

    # listings

    def search_ids(self, query: str, limit: int = 200) -> list[int]:
        fq = fts_query(query)
        if not fq:
            return []
        rows = self.c.execute(
            'SELECT rowid FROM items_fts WHERE items_fts MATCH ? ORDER BY rank LIMIT ?', (fq, limit)
        ).fetchall()
        return [r[0] for r in rows]

    def list_ids(self, mode: str, arg: str, uid: int) -> list[int]:
        if mode == 'search':
            return self.search_ids(arg)
        if mode == 'inbox':
            if _shared_reads:
                sql = (
                    "SELECT id FROM items WHERE status='inbox' AND read_at IS NULL "
                    'ORDER BY created_at DESC, id DESC'
                )
                args: tuple = ()
            else:
                sql = (
                    "SELECT id FROM items WHERE status='inbox' AND id NOT IN "
                    "(SELECT item_id FROM reads WHERE user_id=?) ORDER BY created_at DESC, id DESC"
                )
                args = (uid,)
        elif mode == 'all':
            sql, args = "SELECT id FROM items WHERE status='inbox' ORDER BY created_at DESC, id DESC", ()
        elif mode == 'star':
            sql, args = (
                "SELECT id FROM items WHERE starred=1 AND status='inbox' ORDER BY created_at DESC, id DESC",
                (),
            )
        elif mode == 'archive':
            sql, args = "SELECT id FROM items WHERE status='archived' ORDER BY archived_at DESC, id DESC", ()
        elif mode == 'cat':
            sql = (
                'SELECT id FROM items WHERE category=? '
                "ORDER BY (status='archived'), created_at DESC, id DESC"
            )
            args = (arg,)
        elif mode == 'item':
            try:
                return [int(arg)] if self.get_item(int(arg)) else []
            except ValueError:
                return []
        else:
            return []
        return [r[0] for r in self.c.execute(sql, args).fetchall()]

    def created_since(self, ts: int) -> list[int]:
        return [r[0] for r in self.c.execute('SELECT created_at FROM items WHERE created_at>=?', (ts,)).fetchall()]

    def migrate_reads_to_shared(self) -> None:
        """Однократно переносит персональные отметки в общую. Повторный запуск не нужен."""
        if self.get_meta('shared_reads_migrated'):
            return
        self.c.execute(
            'UPDATE items SET read_at=('
            'SELECT MIN(r.read_at) FROM reads r WHERE r.item_id=items.id'
            ') WHERE read_at IS NULL AND EXISTS ('
            'SELECT 1 FROM reads r WHERE r.item_id=items.id'
            ')'
        )
        self.set_meta('shared_reads_migrated', '1')

    def reads_since(self, ts: int) -> int:
        if _shared_reads:
            return self._scalar('SELECT COUNT(*) FROM items WHERE read_at>=?', (ts,))
        return self._scalar('SELECT COUNT(*) FROM reads WHERE read_at>=?', (ts,))

    def stats(self, uid: int) -> dict[str, Any]:
        unread = self.list_ids('inbox', '', uid)
        return {
            'total': self._scalar('SELECT COUNT(*) FROM items'),
            'inbox': self._scalar("SELECT COUNT(*) FROM items WHERE status='inbox'"),
            'archived': self._scalar("SELECT COUNT(*) FROM items WHERE status='archived'"),
            'starred': self._scalar('SELECT COUNT(*) FROM items WHERE starred=1'),
            'week': self._scalar('SELECT COUNT(*) FROM items WHERE created_at>=?', (now() - 7 * 86400,)),
            'users': self._scalar('SELECT COUNT(*) FROM users'),
            'unread_me': len(unread),
            'oldest': self.get_item(unread[-1]) if unread else None,
            'domains': self._rows(
                "SELECT domain, COUNT(*) AS n FROM items WHERE domain IS NOT NULL AND domain<>'' "
                'GROUP BY domain ORDER BY n DESC LIMIT 5'
            ),
        }

    # views

    def get_view(self, uid: int) -> dict[str, Any] | None:
        return self._row('SELECT * FROM views WHERE user_id=?', (uid,))

    def set_view(
        self,
        uid: int,
        mode: str,
        arg: str = '',
        pos: int = 0,
        chat_id: int | None = None,
        card_msg_id: int | None = None,
    ) -> None:
        self.c.execute(
            'INSERT INTO views (user_id, mode, arg, pos, chat_id, card_msg_id) VALUES (?,?,?,?,?,?) '
            'ON CONFLICT(user_id) DO UPDATE SET mode=excluded.mode, arg=excluded.arg, pos=excluded.pos, '
            'chat_id=excluded.chat_id, card_msg_id=excluded.card_msg_id',
            (uid, mode, arg, pos, chat_id, card_msg_id),
        )

    def set_pos(self, uid: int, pos: int) -> None:
        self.c.execute('UPDATE views SET pos=? WHERE user_id=?', (pos, uid))

    def set_card_msg(self, uid: int, chat_id: int, msg_id: int) -> None:
        self.c.execute('UPDATE views SET chat_id=?, card_msg_id=? WHERE user_id=?', (chat_id, msg_id, uid))

    def set_aux(self, uid: int, msg_ids: int | list[int] | None) -> None:
        if isinstance(msg_ids, list):
            value = ','.join(str(i) for i in msg_ids) or None
        else:
            value = msg_ids
        self.c.execute('UPDATE views SET aux_msg_id=? WHERE user_id=?', (value, uid))

    def set_edit(self, uid: int, iid: int | None) -> None:
        self.c.execute('UPDATE views SET edit_item=? WHERE user_id=?', (iid, uid))

    def set_remind_input(self, uid: int, iid: int | None) -> None:
        self.c.execute('UPDATE views SET remind_item=? WHERE user_id=?', (iid, uid))
