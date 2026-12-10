import asyncio
import time
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from inboxbot.db import connect
from inboxbot.handlers import capture
from inboxbot.repo import Repo
from inboxbot.web.server import create_app
from test_web import TOKEN, init_data


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_document(self, chat_id, file_id):
        self.sent.append((chat_id, file_id))


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'pending.db'))
    r.add_user(1, 'vanya', 'Ваня')
    return r


@pytest.fixture(autouse=True)
def clean_pending():
    capture.pending.clear()
    yield
    capture.pending.clear()


def test_pending_category_is_applied_to_new_items(repo):
    capture.set_pending(1, 'Фильмы')
    first = repo.add_item(kind='note', title='a', note='a', added_by=1)
    capture.apply_pending_category(repo, 1, first)
    assert repo.get_item(first)['category'] == 'Фильмы'
    assert repo.get_item(first)['category_src'] == 'hashtag'

    second = repo.add_item(kind='note', title='b', note='b', added_by=1)
    capture.apply_pending_category(repo, 1, second)
    assert repo.get_item(second)['category'] == 'Фильмы'


def test_pending_expires(repo):
    capture.set_pending(1, 'Книги')
    capture.pending[1]['until'] = time.monotonic() - 1
    iid = repo.add_item(kind='note', title='a', note='a', added_by=1)
    capture.apply_pending_category(repo, 1, iid)
    assert repo.get_item(iid)['category'] is None


def test_pending_is_marked_used(repo):
    capture.set_pending(1, 'Авто')
    assert capture.pending_unused(1) is not None
    capture.take_pending(1)
    assert capture.pending_unused(1) is None


def test_is_forward_detects_origin():
    assert capture.is_forward(SimpleNamespace(forward_origin=object()))
    assert capture.is_forward(SimpleNamespace(forward_from=object()))
    assert not capture.is_forward(SimpleNamespace())


def test_send_file_to_chat(repo):
    iid = repo.add_item(kind='document', title='Договор', file_id='doc1', file_name='a.pdf', added_by=1)
    bot = FakeBot()

    async def scenario():
        app = create_app(repo, TOKEN, bot=bot)
        async with TestClient(TestServer(app)) as client:
            headers = {'Authorization': 'tma ' + init_data(1, int(time.time()))}
            resp = await client.post(f'/api/items/{iid}/send', headers=headers)
            assert resp.status == 204
            assert bot.sent == [(1, 'doc1')]

            missing = await client.post(f'/api/items/999/send', headers=headers)
            assert missing.status == 404

    asyncio.run(scenario())
