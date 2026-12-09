import re
import sqlite3
import time
from typing import Any

WORD = re.compile(r'\w+')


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

    def delete_item(self, iid: int) -> None:
        self.c.execute('DELETE FROM items WHERE id=?', (iid,))

    def set_category(self, iid: int, name: str | None, src: str | None) -> None:
        self.c.execute('UPDATE items SET category=?, category_src=? WHERE id=?', (name, src, iid))

    def labeled_items(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM items WHERE category_src='manual' AND category IS NOT NULL")

    def category_counts(self) -> list[dict[str, Any]]:
        return self._rows(
            'SELECT category AS name, COUNT(*) AS n FROM items WHERE category IS NOT NULL '
            'GROUP BY category ORDER BY n DESC, category'
        )

    def set_remind(self, iid: int, ts: int | None) -> None:
        self.c.execute('UPDATE items SET remind_at=? WHERE id=?', (ts, iid))

    def due_reminders(self, ts: int) -> list[dict[str, Any]]:
        return self._rows('SELECT * FROM items WHERE remind_at IS NOT NULL AND remind_at<=?', (ts,))

    def forgotten_item(self, before: int) -> dict[str, Any] | None:
        return self._row(
            "SELECT * FROM items WHERE status='inbox' AND created_at<? ORDER BY RANDOM() LIMIT 1", (before,)
        )

    def all_items(self) -> list[dict[str, Any]]:
        items = self._rows('SELECT * FROM items ORDER BY id')
        for item in items:
            item['tags'] = self.item_tags(item['id'])
        return items

    # tags

    def item_tags(self, iid: int) -> list[str]:
        rows = self._rows(
            'SELECT t.name FROM tags t JOIN item_tags it ON it.tag_id=t.id WHERE it.item_id=? ORDER BY t.name', (iid,)
        )
        return [r['name'] for r in rows]

    def add_tags(self, iid: int, names: list[str]) -> None:
        for name in names:
            self.c.execute('INSERT OR IGNORE INTO tags (name) VALUES (?)', (name,))
            self.c.execute(
                'INSERT OR IGNORE INTO item_tags (item_id, tag_id) SELECT ?, id FROM tags WHERE name=?', (iid, name)
            )

    def remove_tags(self, iid: int, names: list[str]) -> None:
        for name in names:
            self.c.execute(
                'DELETE FROM item_tags WHERE item_id=? AND tag_id=(SELECT id FROM tags WHERE name=?)', (iid, name)
            )

    def tag_counts(self) -> list[dict[str, Any]]:
        return self._rows(
            'SELECT t.name, COUNT(*) AS n FROM tags t JOIN item_tags it ON it.tag_id=t.id '
            'GROUP BY t.name ORDER BY n DESC, t.name'
        )

    # reads

    def is_read(self, iid: int, uid: int) -> bool:
        return self._row('SELECT 1 FROM reads WHERE item_id=? AND user_id=?', (iid, uid)) is not None

    def set_read(self, iid: int, uid: int, on: bool) -> None:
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
            sql = (
                "SELECT id FROM items WHERE status='inbox' AND id NOT IN "
                "(SELECT item_id FROM reads WHERE user_id=?) ORDER BY created_at DESC, id DESC"
            )
            args: tuple = (uid,)
        elif mode == 'all':
            sql, args = 'SELECT id FROM items ORDER BY created_at DESC, id DESC', ()
        elif mode == 'star':
            sql, args = 'SELECT id FROM items WHERE starred=1 ORDER BY created_at DESC, id DESC', ()
        elif mode == 'archive':
            sql, args = "SELECT id FROM items WHERE status='archived' ORDER BY archived_at DESC, id DESC", ()
        elif mode == 'cat':
            sql = 'SELECT id FROM items WHERE category=? ORDER BY created_at DESC, id DESC'
            args = (arg,)
        elif mode == 'tag':
            sql = (
                'SELECT i.id FROM items i JOIN item_tags it ON it.item_id=i.id JOIN tags t ON t.id=it.tag_id '
                'WHERE t.name=? ORDER BY i.created_at DESC, i.id DESC'
            )
            args = (arg,)
        else:
            return []
        return [r[0] for r in self.c.execute(sql, args).fetchall()]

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

    def set_aux(self, uid: int, msg_id: int | None) -> None:
        self.c.execute('UPDATE views SET aux_msg_id=? WHERE user_id=?', (msg_id, uid))

    def set_edit(self, uid: int, iid: int | None) -> None:
        self.c.execute('UPDATE views SET edit_item=? WHERE user_id=?', (iid, uid))
