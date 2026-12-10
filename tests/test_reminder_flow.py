import asyncio
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from aiohttp.test_utils import TestClient, TestServer

from inboxbot.config import Settings
from inboxbot.db import connect
from inboxbot.handlers.capture import auto_remind
from inboxbot.jobs import tick
from inboxbot.repo import Repo, now
from inboxbot.web.server import create_app
from test_web import TOKEN, init_data


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, reply_markup=None):
        self.sent.append((chat_id, text))


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'flow.db'))
    r.add_user(1, 'vanya', 'Ваня')
    r.add_user(2, 'petya', 'Петя')
    return r


def cfg(**kw):
    return Settings(bot_token='x', timezone='Europe/Moscow', **kw)


def test_reminder_goes_only_to_author(repo):
    iid = repo.add_item(kind='note', title='Позвонить', note='Позвонить', added_by=1)
    repo.set_remind(iid, now() - 1, 'manual', 1)

    bot = FakeBot()
    today = datetime.now(ZoneInfo('Europe/Moscow')).date().isoformat()
    repo.set_meta('digest_date', today)

    asyncio.run(tick(bot, repo, cfg(digest_hour=23)))

    assert [chat for chat, _ in bot.sent] == [1]
    assert 'Позвонить' in bot.sent[0][1]
    assert repo.get_item(iid)['remind_at'] is None


def test_auto_remind_from_text_is_marked(repo):
    iid = repo.add_item(kind='note', title='Созвон', note='Созвон завтра в 9', added_by=1)
    auto_remind(repo, cfg(), iid, 'Созвон завтра в 9', 1)
    item = repo.get_item(iid)
    assert item['remind_src'] == 'text' and item['remind_by'] == 1
    assert item['remind_at'] > now()


def test_auto_remind_does_not_override_existing(repo):
    iid = repo.add_item(kind='note', title='x', note='x', added_by=1)
    repo.set_remind(iid, now() + 9999, 'manual', 2)
    auto_remind(repo, cfg(), iid, 'завтра в 9', 1)
    item = repo.get_item(iid)
    assert item['remind_src'] == 'manual' and item['remind_by'] == 2


def test_api_sets_and_clears_remind_at(repo):
    iid = repo.add_item(kind='note', title='x', note='x', added_by=1)
    target = datetime.now(ZoneInfo('Europe/Moscow')) + timedelta(days=2)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN, rules=None, tz='Europe/Moscow'))) as client:
            headers = {'Authorization': 'tma ' + init_data(1, int(time.time()))}
            body = await (
                await client.patch(f'/api/items/{iid}', headers=headers, json={'remind_at': target.isoformat()})
            ).json()
            assert body['remind_src'] == 'manual' and body['remind_at'] is not None

            past = (datetime.now(ZoneInfo('Europe/Moscow')) - timedelta(hours=1)).isoformat()
            assert (
                await client.patch(f'/api/items/{iid}', headers=headers, json={'remind_at': past})
            ).status == 400
            assert (
                await client.patch(f'/api/items/{iid}', headers=headers, json={'remind_at': '2027-01-01T10:00:00'})
            ).status == 400

            body = await (await client.patch(f'/api/items/{iid}', headers=headers, json={'remind_at': None})).json()
            assert body['remind_at'] is None and body['remind_src'] is None

    asyncio.run(scenario())


def test_meta_has_remind_presets(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN, tz='Europe/Moscow'))) as client:
            headers = {'Authorization': 'tma ' + init_data(1, int(time.time()))}
            body = await (await client.get('/api/meta', headers=headers)).json()
            codes = [p['code'] for p in body['remind_presets']]
            assert codes == ['p1h', 'tm9', 'p3d', 'mon']
            assert all(p['at'] for p in body['remind_presets'])

    asyncio.run(scenario())
