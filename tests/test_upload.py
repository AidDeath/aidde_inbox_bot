import asyncio
import time

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from inboxbot import storage
from inboxbot.db import connect
from inboxbot.repo import Repo
from inboxbot.web.server import create_app
from test_web import TOKEN, init_data

PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 100


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'upload.db'))
    r.add_user(1, 'vanya', 'Ваня')
    storage.set_root(tmp_path / 'files')
    return r


def auth() -> dict:
    return {'Authorization': 'tma ' + init_data(1, int(time.time()))}


def run(scenario):
    asyncio.run(scenario())


def test_upload_creates_photo_and_serves_it(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            form = FormData()
            form.add_field('file', PNG, filename='скрин.png', content_type='image/png')
            form.add_field('text', 'Скриншот настроек')
            resp = await client.post('/api/upload', headers=auth(), data=form)
            assert resp.status == 201
            item = await resp.json()
            assert item['kind'] == 'photo' and item['title'] == 'Скриншот настроек'
            assert item['has_file'] is True

            got = await client.get(f"/api/items/{item['id']}/file", headers=auth())
            assert got.status == 200 and await got.read() == PNG

    run(scenario)


def test_upload_requires_file(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            form = FormData()
            form.add_field('text', 'без файла')
            resp = await client.post('/api/upload', headers=auth(), data=form)
            assert resp.status == 400

    run(scenario)


def test_upload_size_limit(repo, monkeypatch):
    monkeypatch.setattr(storage, 'MAX_UPLOAD', 10)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            form = FormData()
            form.add_field('file', PNG, filename='big.png', content_type='image/png')
            resp = await client.post('/api/upload', headers=auth(), data=form)
            assert resp.status == 413

    run(scenario)


def test_delete_removes_uploaded_file(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            form = FormData()
            form.add_field('file', PNG, filename='doc.pdf', content_type='application/pdf')
            item = await (await client.post('/api/upload', headers=auth(), data=form)).json()
            path = storage.path(repo.get_item(item['id'])['storage_path'])
            assert path.exists()

            assert (await client.delete(f"/api/items/{item['id']}", headers=auth())).status == 204
            assert not path.exists()

    run(scenario)
