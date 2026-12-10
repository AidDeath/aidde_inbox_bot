import asyncio
import time
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from inboxbot.classify import load_rules
from inboxbot.db import connect
from inboxbot.handlers import capture
from inboxbot.repo import Repo
from inboxbot.web.server import create_app
from test_web import TOKEN, init_data


class FakeBot:
    def __init__(self):
        self.sent = []
        self.edited = []

    async def send_document(self, chat_id, file_id):
        self.sent.append((chat_id, file_id))

    async def edit_message_text(self, **kwargs):
        self.edited.append(kwargs)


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


def test_claim_marks_used_and_returns_previous(repo):
    capture.set_pending(1, 'Авто')
    category, previous = capture.claim_pending(1)
    assert category == 'Авто' and previous is None
    assert capture.pending_unused(1) is None
    # Повторный новый элемент в том же окне тоже получает категорию.
    assert capture.claim_pending(1)[0] == 'Авто'


def test_category_moves_from_previous_card_to_new_item(repo):
    capture.set_pending(1, 'Секреты')
    old = repo.add_item(kind='note', title='old', note='old', added_by=1)
    # Таймер успел поставить категорию предыдущей карточке.
    capture.pending[1]['used'] = True
    capture.pending[1]['applied_to'] = old
    repo.set_category(old, 'Секреты', 'hashtag')

    new = repo.add_item(kind='photo', title='photo', file_id='p1', added_by=1)
    capture.apply_pending_category(repo, 1, new)

    assert repo.get_item(new)['category'] == 'Секреты'
    assert repo.get_item(old)['category'] is None


def test_race_when_delayed_apply_runs_first(repo, monkeypatch):
    monkeypatch.setattr(capture, 'PENDING_DELAY', 0)
    old = repo.add_item(kind='note', title='old', note='old', added_by=1)
    repo.set_view(1, 'all', '', 0, 100, 5)

    async def scenario():
        capture.set_pending(1, 'Секреты')
        await capture.apply_pending_later(FakeBot(), repo, load_rules(), 1, 'Секреты')
        assert repo.get_item(old)['category'] == 'Секреты'

        photo = repo.add_item(kind='photo', title='photo', file_id='p1', added_by=1)
        capture.apply_pending_category(repo, 1, photo)
        assert repo.get_item(photo)['category'] == 'Секреты'
        assert repo.get_item(old)['category'] is None

    asyncio.run(scenario())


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
