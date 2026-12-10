import asyncio
import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from inboxbot.db import connect
from inboxbot.classify import load_rules
from inboxbot.repo import Repo
from inboxbot.web.server import create_app
from test_web import TOKEN, init_data


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'api.db'))
    r.add_user(1, 'vanya', 'Ваня')
    r.add_user(2, 'petya', 'Петя')
    return r


def auth(uid: int) -> dict:
    return {'Authorization': 'tma ' + init_data(uid, int(time.time()))}


def run(scenario):
    asyncio.run(scenario())


def test_list_and_detail(repo):
    a = repo.add_item(kind='note', title='Про sqlite', note='Про sqlite WAL', added_by=2)
    repo.set_category(a, 'Пометки', 'manual')

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            resp = await client.get('/api/items', headers=auth(1))
            body = await resp.json()
            assert body['total'] == 1
            item = body['items'][0]
            assert item['id'] == a and item['added_by'] == 'Петя'
            assert item['category'] == 'Пометки' and item['category_source'] == 'manual'
            assert item['read'] is False

            detail = await (await client.get(f'/api/items/{a}', headers=auth(1))).json()
            assert detail['note'] == 'Про sqlite WAL' and detail['can_delete'] is False

            assert (await client.get('/api/items/999', headers=auth(1))).status == 404
            assert (await client.get('/api/items?mode=bogus', headers=auth(1))).status == 400

    run(scenario)


def test_patch_flags_and_category(repo):
    a = repo.add_item(kind='note', title='x', note='x', added_by=1)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            resp = await client.patch(
                f'/api/items/{a}', headers=auth(1), json={'starred': True, 'read': True, 'category': 'Фильмы'}
            )
            assert resp.status == 200
            body = await resp.json()
            assert body['starred'] and body['read'] and body['category'] == 'Фильмы'
            assert body['category_source'] == 'manual'

            bad = await client.patch(f'/api/items/{a}', headers=auth(1), json={'category': 'Нет такой'})
            assert bad.status == 400

            unknown = await client.patch(f'/api/items/{a}', headers=auth(1), json={'hack': 1})
            assert unknown.status == 400

            bad_bool = await client.patch(f'/api/items/{a}', headers=auth(1), json={'starred': 'yes'})
            assert bad_bool.status == 400

            cleared = await client.patch(f'/api/items/{a}', headers=auth(1), json={'category': None})
            assert (await cleared.json())['category'] is None

    run(scenario)


def test_patch_note_updates_title(repo):
    a = repo.add_item(kind='note', title='old', note='old', added_by=1)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            resp = await client.patch(f'/api/items/{a}', headers=auth(1), json={'note': 'Новая мысль\nтекст'})
            body = await resp.json()
            assert body['title'] == 'Новая мысль'
            assert 'tags' not in body

            removed = await client.patch(f'/api/items/{a}', headers=auth(1), json={'tags_add': ['x']})
            assert removed.status == 400

    run(scenario)


def test_archive_and_remind(repo):
    a = repo.add_item(kind='note', title='x', note='x', added_by=1)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            body = await (await client.patch(f'/api/items/{a}', headers=auth(1), json={'archived': True})).json()
            assert body['archived'] is True
            inbox = await (await client.get('/api/items', headers=auth(1))).json()
            assert inbox['total'] == 0
            archive = await (await client.get('/api/items?mode=archive', headers=auth(1))).json()
            assert archive['total'] == 1

            body = await (await client.patch(f'/api/items/{a}', headers=auth(1), json={'remind_in_days': 3})).json()
            assert body['remind_at'] is not None
            bad = await client.patch(f'/api/items/{a}', headers=auth(1), json={'remind_in_days': 999})
            assert bad.status == 400

    run(scenario)


def test_delete_only_by_author_or_owner(repo):
    a = repo.add_item(kind='note', title='x', note='x', added_by=2)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            assert (await client.delete(f'/api/items/{a}', headers=auth(1))).status == 403
            assert (await client.delete(f'/api/items/{a}', headers=auth(2))).status == 204
            assert repo.get_item(a) is None

    run(scenario)


def test_meta_contains_categories_and_stats(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            body = await (await client.get('/api/meta', headers=auth(1))).json()
            names = [c['name'] for c in body['categories']]
            assert 'Фильмы' in names
            assert body['me']['name'] == 'Ваня'
            assert 'total' in body['stats']

    run(scenario)


def test_webapp_is_served_and_api_stays_protected(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            resp = await client.get('/')
            assert resp.status == 200 and 'text/html' in resp.headers['Content-Type']
            assert 'id="app"' in await resp.text()

            resp = await client.get('/app.js')
            assert resp.status == 200
            assert (await client.get('/vendor/preact.module.js')).status == 200
            assert (await client.get('/api/items')).status == 401

    run(scenario)


def test_body_must_be_json_object(repo):
    a = repo.add_item(kind='note', title='x', note='x', added_by=1)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            resp = await client.patch(f'/api/items/{a}', headers=auth(1), data='not json')
            assert resp.status == 400
            resp = await client.patch(f'/api/items/{a}', headers=auth(1), json=[1, 2])
            assert resp.status == 400

    run(scenario)


def test_all_mode_hides_archived(repo):
    a = repo.add_item(kind='note', title='a', note='a', added_by=1)
    b = repo.add_item(kind='note', title='b', note='b', added_by=1)
    repo.update_item(b, status='archived', archived_at=1, archived_by=1)
    assert repo.list_ids('all', '', 1) == [a]
    assert repo.list_ids('archive', '', 1) == [b]


def test_secrets_hide_snippet_in_list_but_not_in_detail(repo):
    a = repo.add_item(kind='note', title='Пароль от роутера', note='admin: hunter2', added_by=1)
    repo.set_category(a, 'Секреты', 'manual')

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN, rules=load_rules()))) as client:
            listed = await (await client.get('/api/items?mode=all', headers=auth(1))).json()
            assert listed['items'][0]['snippet'] == ''
            detail = await (await client.get(f'/api/items/{a}', headers=auth(1))).json()
            assert detail['note'] == 'admin: hunter2'

    run(scenario)


def test_card_text_hides_secret_content():
    from inboxbot.ui import card_text

    item = {
        'id': 1, 'kind': 'note', 'title': 'Пароль', 'domain': None, 'content': '',
        'description': 'подсказка', 'note': 'admin: hunter2', 'url': None, 'category': 'Секреты',
        'category_src': 'manual', 'starred': 0, 'status': 'inbox', 'remind_at': None, 'created_at': 0,
    }
    text = card_text(item, False, 'Ваня', '📥 Входящие')
    assert 'Пароль' in text and 'hunter2' not in text and 'подсказка' not in text
    assert 'Содержимое скрыто' in text

    item['category'] = 'Пометки'
    text = card_text(item, False, 'Ваня', '📥 Входящие')
    assert 'hunter2' in text


def test_bot_card_buttons_are_icons_only():
    from inboxbot.ui import card_kb

    item = {
        'id': 1, 'kind': 'note', 'title': 'x', 'url': None, 'file_id': None,
        'starred': 0, 'status': 'inbox', 'remind_at': None, 'content': '',
    }
    kb = card_kb(item, read=False)
    labels = [b.text for row in kb.inline_keyboard for b in row]
    assert labels, 'кнопки не отрисованы'
    assert all(len(b) <= 3 for b in labels), labels


def test_webapp_assets_are_versioned_and_not_cached_stale(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            resp = await client.get('/')
            html = await resp.text()
            assert '__V__' not in html
            assert 'app.js?v=' in html and 'style.css?v=' in html
            assert resp.headers['Cache-Control'] == 'no-cache'

            js = await client.get('/app.js')
            assert js.status == 200
            assert js.headers['Cache-Control'] == 'no-cache'

    asyncio.run(scenario())


def test_miniapp_url_carries_asset_version():
    from inboxbot.web.server import versioned_url

    url = versioned_url('https://example.ts.net')
    assert url.startswith('https://example.ts.net?v=')
    assert '?v=' in versioned_url('https://example.ts.net/?x=1') or '&v=' in versioned_url('https://example.ts.net/?x=1')


def test_meta_categories_carry_icons(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN, rules=load_rules()))) as client:
            body = await (await client.get('/api/meta', headers=auth(1))).json()
            by_name = {c['name']: c['icon'] for c in body['categories']}
            assert by_name['Фильмы'] == '🎬'
            assert by_name['Секреты'] == '🔒'

    asyncio.run(scenario())


def test_star_hides_archived_and_category_shows_archived_last(repo):
    a = repo.add_item(kind='note', title='a', note='a', added_by=1)
    b = repo.add_item(kind='note', title='b', note='b', added_by=1)
    repo.update_item(a, starred=1)
    repo.update_item(b, starred=1)
    repo.update_item(b, status='archived', archived_at=2, archived_by=1)
    assert repo.list_ids('star', '', 1) == [a]

    repo.set_category(a, 'Фильмы', 'manual')
    repo.set_category(b, 'Фильмы', 'manual')
    assert repo.list_ids('cat', 'Фильмы', 1) == [a, b]


def test_webapp_serves_favicon(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            for path in ('/favicon.ico', '/favicon.png', '/apple-touch-icon.png'):
                resp = await client.get(path)
                assert resp.status == 200, path
                assert resp.headers['Content-Type'].startswith('image'), path

    asyncio.run(scenario())


def test_link_first_message_shows_url_in_note_text():
    from inboxbot.ui import card_text

    base = {
        'id': 1, 'kind': 'link', 'title': 'Заголовок страницы', 'domain': 'example.com',
        'content': '', 'description': '', 'category': None, 'category_src': None,
        'starred': 0, 'status': 'inbox', 'remind_at': None, 'created_at': 0, 'password_hash': None,
    }
    first = dict(base, url='https://example.com/a', note='https://example.com/a\nкомментарий')
    text = card_text(first, False, 'Ваня', '📥 Входящие')
    assert 'https://example.com/a' in text and 'комментарий' in text

    inside = dict(base, url='https://example.com/b', note='Смотри https://example.com/b')
    text = card_text(inside, False, 'Ваня', '📥 Входящие')
    assert 'https://example.com/b' not in text and 'Смотри' in text
