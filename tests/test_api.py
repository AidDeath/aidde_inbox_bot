import asyncio
import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from inboxbot.db import connect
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
    repo.add_tags(a, ['sqlite'])

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            resp = await client.get('/api/items', headers=auth(1))
            body = await resp.json()
            assert body['total'] == 1
            item = body['items'][0]
            assert item['id'] == a and item['added_by'] == 'Петя'
            assert item['tags'] == ['sqlite'] and item['read'] is False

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
                f'/api/items/{a}', headers=auth(1), json={'starred': True, 'read': True, 'category': 'Дом'}
            )
            assert resp.status == 200
            body = await resp.json()
            assert body['starred'] and body['read'] and body['category'] == 'Дом'
            assert body['category_auto'] is False

            bad = await client.patch(f'/api/items/{a}', headers=auth(1), json={'category': 'Нет такой'})
            assert bad.status == 400

            unknown = await client.patch(f'/api/items/{a}', headers=auth(1), json={'hack': 1})
            assert unknown.status == 400

            bad_bool = await client.patch(f'/api/items/{a}', headers=auth(1), json={'starred': 'yes'})
            assert bad_bool.status == 400

            cleared = await client.patch(f'/api/items/{a}', headers=auth(1), json={'category': None})
            assert (await cleared.json())['category'] is None

    run(scenario)


def test_patch_note_updates_title_and_tags(repo):
    a = repo.add_item(kind='note', title='old', note='old', added_by=1)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            resp = await client.patch(
                f'/api/items/{a}', headers=auth(1), json={'note': 'Новая мысль\nтекст #идеи'}
            )
            body = await resp.json()
            assert body['title'] == 'Новая мысль'
            assert 'идеи' in body['tags']

            resp = await client.patch(f'/api/items/{a}', headers=auth(1), json={'tags_add': ['work'], 'tags_remove': ['идеи']})
            assert set((await resp.json())['tags']) == {'work'}

            bad = await client.patch(f'/api/items/{a}', headers=auth(1), json={'tags_add': ['x']})
            assert bad.status == 400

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
            assert 'Разработка' in names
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
