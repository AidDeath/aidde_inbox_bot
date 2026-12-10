import asyncio

import pytest

from inboxbot.db import connect
from inboxbot.fetch import UnsafeURL, extract_urls, fetch_preview, normalize_url, parse_html
from inboxbot.repo import Repo, now
from inboxbot.ui import PAGE_LIMIT, esc, paginate, parse_duration


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'test.db'))
    r.add_user(1, 'vanya', 'Ваня')
    return r


def test_normalize_strips_tracking_and_trailing_slash():
    assert normalize_url('HTTPS://Example.com/Path/?utm_source=x&b=2&a=1#frag') == 'https://example.com/Path?a=1&b=2'


def test_extract_urls_trims_trailing_punctuation():
    assert extract_urls('смотри https://a.ru/x). и ещё') == ['https://a.ru/x']


def test_search_finds_prefix_and_ignores_unrelated(repo):
    repo.add_item(kind='note', title='Nginx reverse proxy', note='tuning buffers', added_by=1)
    assert repo.search_ids('nginx prox')
    assert repo.search_ids('kubernetes') == []


def test_archive_removes_from_inbox_list(repo):
    iid = repo.add_item(kind='note', title='a', note='a', added_by=1)
    assert repo.list_ids('inbox', '', 1) == [iid]
    repo.update_item(iid, status='archived', archived_at=now(), archived_by=1)
    assert repo.list_ids('inbox', '', 1) == []
    assert repo.list_ids('archive', '', 1) == [iid]


def test_read_mark_is_per_user(repo):
    repo.add_user(2, 'petya', 'Петя')
    iid = repo.add_item(kind='note', title='a', note='a', added_by=1)
    repo.set_read(iid, 1, True)
    assert repo.list_ids('inbox', '', 1) == []
    assert repo.list_ids('inbox', '', 2) == [iid]


def test_unsafe_hosts_are_refused():
    with pytest.raises(UnsafeURL):
        asyncio.run(fetch_preview('http://127.0.0.1:8080/'))
    with pytest.raises(UnsafeURL):
        asyncio.run(fetch_preview('file:///etc/passwd'))


def test_parse_html_prefers_og_and_article():
    html = b"""<html><head><title>T</title><meta property="og:title" content="OG title">
    <meta name="description" content="desc"></head><body><nav>menu</nav>
    <article><p>Hello world</p><script>x=1</script></article></body></html>"""
    p = parse_html('https://e.com/a', html)
    assert p.title == 'OG title'
    assert p.description == 'desc'
    assert 'Hello world' in p.content
    assert 'menu' not in p.content and 'x=1' not in p.content


def test_paginate_keeps_pages_within_limit():
    text = '\n'.join(f'строка {i} & <b> ' * 20 for i in range(400))
    pages = paginate(text)
    assert len(pages) > 1
    assert all(len(esc(p)) <= PAGE_LIMIT for p in pages)


def test_aux_and_edit_state(repo):
    repo.set_view(1, 'inbox', '', 0, 100, 5)
    repo.set_aux(1, 77)
    repo.set_edit(1, 9)
    view = repo.get_view(1)
    assert view['aux_msg_id'] == 77 and view['edit_item'] == 9
    repo.set_aux(1, None)
    repo.set_edit(1, None)
    view = repo.get_view(1)
    assert view['aux_msg_id'] is None and view['edit_item'] is None


def test_migration_adds_missing_view_columns(tmp_path):
    import sqlite3

    path = tmp_path / 'old.db'
    old = sqlite3.connect(path)
    old.execute(
        'CREATE TABLE views (user_id INTEGER PRIMARY KEY, mode TEXT NOT NULL, arg TEXT NOT NULL DEFAULT "", '
        'pos INTEGER NOT NULL DEFAULT 0, chat_id INTEGER, card_msg_id INTEGER)'
    )
    old.commit()
    old.close()
    conn = connect(path)
    cols = {row[1] for row in conn.execute('PRAGMA table_info(views)')}
    assert {'aux_msg_id', 'edit_item'} <= cols


def test_parse_duration():
    assert parse_duration('3d') == 3 * 86400
    assert parse_duration('2ч') == 7200
    assert parse_duration('soon') is None


def test_shared_reads_close_item_for_everyone(repo):
    from inboxbot import repo as repo_module

    repo_module.set_shared_reads(True)
    try:
        iid = repo.add_item(kind='note', title='a', note='a', added_by=1)
        repo.set_read(iid, 1, True)
        assert repo.is_read(iid, 1) and repo.is_read(iid, 2)
        assert repo.list_ids('inbox', '', 2) == []
        assert repo.reads_since(0) == 1

        repo.set_read(iid, 2, False)
        assert not repo.is_read(iid, 1)
        assert repo.list_ids('inbox', '', 1) == [iid]
    finally:
        repo_module.set_shared_reads(False)


def test_shared_reads_migration_runs_once(repo):
    from inboxbot import repo as repo_module

    a = repo.add_item(kind='note', title='a', note='a', added_by=1)
    b = repo.add_item(kind='note', title='b', note='b', added_by=1)
    repo.set_read(a, 1, True)  # старая персональная отметка

    repo_module.set_shared_reads(True)
    try:
        repo.migrate_reads_to_shared()
        assert repo.is_read(a, 1) and repo.is_read(a, 2)
        assert not repo.is_read(b, 1)

        # Сняли отметку и перезапустились: миграция больше не возвращает её.
        repo.set_read(a, 1, False)
        repo.migrate_reads_to_shared()
        assert not repo.is_read(a, 1)
    finally:
        repo_module.set_shared_reads(False)
