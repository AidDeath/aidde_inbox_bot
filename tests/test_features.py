import asyncio
import io
import json
import time
import zipfile
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from inboxbot import ocr
from inboxbot.classify import load_rules
from inboxbot.db import connect
from inboxbot.export import export_parts
from inboxbot.items import create_text_item
from inboxbot.repo import Repo
from inboxbot.web.server import create_app
from test_web import TOKEN, init_data


class FakeBot:
    async def get_file(self, file_id):
        return SimpleNamespace(file_size=5, file_path=f'path/{file_id}')

    async def download_file(self, path, destination):
        destination.write(b'hello')


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'features.db'))
    r.add_user(1, 'vanya', 'Ваня')
    r.add_user(2, 'petya', 'Петя')
    return r


def auth(uid: int) -> dict:
    return {'Authorization': 'tma ' + init_data(uid, int(time.time()))}


def run(scenario):
    asyncio.run(scenario())


def test_create_note_via_api(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN, rules=load_rules()))) as client:
            resp = await client.post('/api/items', headers=auth(1), json={'text': 'Купить молоко'})
            assert resp.status == 201
            body = await resp.json()
            assert body['kind'] == 'note' and body['title'] == 'Купить молоко'
            assert (await client.post('/api/items', headers=auth(1), json={'text': '  '})).status == 400
            assert (await client.post('/api/items', headers=auth(1), json={'text': 5})).status == 400

    run(scenario)


def test_duplicate_link_is_not_saved_twice(repo):
    rules = load_rules()
    first, created = create_text_item(repo, rules, 1, 'смотри https://example.com/a?utm_source=x')
    second, created_again = create_text_item(repo, rules, 2, 'https://example.com/a')
    assert created and not created_again
    assert second['id'] == first['id']


def test_bulk_actions_update_only_existing(repo):
    a = repo.add_item(kind='note', title='a', note='a', added_by=1)
    b = repo.add_item(kind='note', title='b', note='b', added_by=1)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN, rules=load_rules()))) as client:
            resp = await client.post(
                '/api/items/bulk', headers=auth(1), json={'ids': [a, b, 999], 'action': 'archive'}
            )
            assert (await resp.json())['updated'] == 2
            assert repo.get_item(a)['status'] == 'archived'

            resp = await client.post(
                '/api/items/bulk', headers=auth(1), json={'ids': [a, b], 'action': 'category', 'category': 'Фильмы'}
            )
            assert resp.status == 200
            assert repo.get_item(b)['category'] == 'Фильмы'

            bad = await client.post('/api/items/bulk', headers=auth(1), json={'ids': [a], 'action': 'delete'})
            assert bad.status == 400
            bad = await client.post(
                '/api/items/bulk', headers=auth(1), json={'ids': [a], 'action': 'category', 'category': 'Нет'}
            )
            assert bad.status == 400
            bad = await client.post('/api/items/bulk', headers=auth(1), json={'ids': list(range(101)), 'action': 'star'})
            assert bad.status == 400

    run(scenario)


def test_stats_have_daily_series_and_categories(repo):
    repo.add_item(kind='note', title='a', note='a', added_by=1)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN, rules=load_rules(), tz='Europe/Moscow'))) as client:
            body = await (await client.get('/api/stats', headers=auth(1))).json()
            assert len(body['daily']) == 30
            assert sum(d['n'] for d in body['daily']) == 1
            assert any(c['name'] == 'Фильмы' for c in body['categories'])
            assert body['total'] == 1

    run(scenario)


def test_export_contains_markdown_and_files(repo):
    iid = repo.add_item(kind='album', title='Фото', note='подпись', added_by=1)
    repo.add_files(iid, [{'kind': 'photo', 'file_id': 'p1', 'file_name': None}, {'kind': 'photo', 'file_id': 'p2', 'file_name': 'x.jpg'}])
    note = repo.add_item(kind='note', title='Заметка', note='текст', added_by=2)

    async def scenario():
        stats: dict[str, int] = {}
        parts = [part async for part in export_parts(repo, FakeBot(), stats)]
        assert len(parts) == 1
        with zipfile.ZipFile(io.BytesIO(parts[0])) as zf:
            names = set(zf.namelist())
            assert f'{iid:05d}.md' in names and f'{note:05d}.md' in names
            assert any(n.endswith('x.jpg') for n in names)
            assert any(n.endswith('01-photo-1.jpg') for n in names)
            md = zf.read(f'{iid:05d}.md').decode()
            assert 'подпись' in md and 'files/' in md
        assert stats == {'items': 2, 'files': 2, 'missing': 0}

    run(scenario)


def test_ocr_is_skipped_without_tesseract(monkeypatch):
    monkeypatch.setattr(ocr.shutil, 'which', lambda name: None)
    ocr.languages.cache_clear()
    try:
        assert ocr.languages() is None
        assert asyncio.run(ocr.recognize(b'img')) == ''
    finally:
        ocr.languages.cache_clear()


def test_ocr_picks_installed_languages(monkeypatch):
    monkeypatch.setattr(ocr.shutil, 'which', lambda name: '/usr/bin/tesseract')

    class Done:
        stdout = 'List of available languages (2):\neng\nrus\n'

    monkeypatch.setattr(ocr.subprocess, 'run', lambda *a, **k: Done())
    ocr.languages.cache_clear()
    try:
        assert ocr.languages() == 'rus+eng'
    finally:
        ocr.languages.cache_clear()


def test_link_title_uses_message_text(repo):
    item, created = create_text_item(repo, load_rules(), 1, 'Смотри https://example.com/x — интересно')
    assert created and item['kind'] == 'link'
    assert item['title'] == 'Смотри — интересно'


def test_page_title_does_not_override_user_text(repo, monkeypatch):
    from inboxbot import items
    from inboxbot.fetch import Preview

    item, _ = create_text_item(repo, load_rules(), 1, 'Заметка про https://example.com/y')
    assert item['title'] == 'Заметка про'

    async def fake_preview(url):
        return Preview(title='Страница сайта', description='d', content='c', domain='example.com')

    monkeypatch.setattr(items, 'fetch_preview', fake_preview)
    asyncio.run(items.fetch_link(repo, load_rules(), item['id']))
    assert repo.get_item(item['id'])['title'] == 'Заметка про'


def test_bare_link_still_gets_page_title(repo, monkeypatch):
    from inboxbot import items
    from inboxbot.fetch import Preview

    item, _ = create_text_item(repo, load_rules(), 1, 'https://example.com/z')
    assert item['title'] == 'https://example.com/z'

    async def fake_preview(url):
        return Preview(title='Страница сайта', description='', content='', domain='example.com')

    monkeypatch.setattr(items, 'fetch_preview', fake_preview)
    asyncio.run(items.fetch_link(repo, load_rules(), item['id']))
    assert repo.get_item(item['id'])['title'] == 'Страница сайта'


def test_link_first_line_keeps_page_title(repo, monkeypatch):
    from inboxbot import items
    from inboxbot.fetch import Preview

    item, _ = create_text_item(repo, load_rules(), 1, 'https://example.com/a\nкомментарий к ссылке')
    assert item['title'] == 'https://example.com/a'

    async def fake_preview(url):
        return Preview(title='Заголовок страницы', description='', content='', domain='example.com')

    monkeypatch.setattr(items, 'fetch_preview', fake_preview)
    asyncio.run(items.fetch_link(repo, load_rules(), item['id']))
    assert repo.get_item(item['id'])['title'] == 'Заголовок страницы'
    assert repo.get_item(item['id'])['note'].endswith('комментарий к ссылке')


def test_link_first_line_with_trailing_text(repo):
    item, _ = create_text_item(repo, load_rules(), 1, 'https://example.com/b — интересно')
    assert item['title'] == 'https://example.com/b'
