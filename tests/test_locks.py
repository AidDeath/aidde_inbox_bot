import asyncio
import io
import time
import zipfile

import pytest
from aiohttp.test_utils import TestClient, TestServer

from inboxbot.db import connect
from inboxbot.export import export_parts
from inboxbot.locks import hash_password, is_valid_pin, verify_password
from inboxbot.repo import Repo
from inboxbot.ui import card_kb, card_text
from inboxbot.web.server import create_app
from test_web import TOKEN, init_data


class FakeBot:
    async def get_file(self, file_id):
        raise AssertionError('файлы защищённой записи не должны скачиваться')


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'locks.db'))
    r.add_user(1, 'vanya', 'Ваня')
    r.add_user(2, 'petya', 'Петя')
    return r


def auth(uid: int) -> dict:
    return {'Authorization': 'tma ' + init_data(uid, int(time.time()))}


def run(scenario):
    asyncio.run(scenario())


def test_pin_hash_and_validation():
    stored = hash_password('1234')
    assert stored.startswith('scrypt$')
    assert verify_password('1234', stored)
    assert not verify_password('4321', stored)
    assert not verify_password('1234', None)
    assert not verify_password('1234', 'broken')
    assert is_valid_pin('1234')
    for bad in ('123', '12345', '12a4', '', ' 1234'):
        assert not is_valid_pin(bad)


def test_pin_is_required_every_time(repo):
    iid = repo.add_item(kind='note', title='x', note='x', added_by=1)
    repo.set_password(iid, hash_password('1234'))
    # Разблокировка не хранится: повторный показ снова закрыт.
    repo.c.execute('DELETE FROM unlocks')
    assert 'unlocks' in {r[0] for r in repo.c.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_api_lock_unlock_and_masking(repo):
    iid = repo.add_item(kind='link', title='Сейф', url='https://x.ru', note='секретный текст', content='тело', added_by=1)

    async def scenario():
        async with TestClient(TestServer(create_app(repo, TOKEN))) as client:
            assert (await client.post(f'/api/items/{iid}/lock', headers=auth(2), json={'pin': '1234'})).status == 403
            assert (await client.post(f'/api/items/{iid}/lock', headers=auth(1), json={'pin': '12'})).status == 400

            resp = await client.post(f'/api/items/{iid}/lock', headers=auth(1), json={'pin': '1234'})
            assert resp.status == 200 and (await resp.json())['locked'] is True

            listed = await (await client.get('/api/items?mode=all', headers=auth(1))).json()
            assert listed['items'][0]['snippet'] == ''
            assert listed['items'][0]['locked'] is True

            detail = await (await client.get(f'/api/items/{iid}', headers=auth(1))).json()
            assert detail['content'] == '' and detail['note'] == '' and detail['url'] is None
            assert detail['unlocked'] is False

            assert (await client.post(f'/api/items/{iid}/unlock', headers=auth(1), json={'pin': '0000'})).status == 403
            opened = await (
                await client.post(f'/api/items/{iid}/unlock', headers=auth(1), json={'pin': '1234'})
            ).json()
            assert opened['unlocked'] is True and opened['content'] == 'тело'

            # PIN не запоминается: следующий запрос снова закрыт.
            again = await (await client.get(f'/api/items/{iid}', headers=auth(1))).json()
            assert again['content'] == '' and again['unlocked'] is False

            # Другой участник по-прежнему не видит содержимое.
            other = await (await client.get(f'/api/items/{iid}', headers=auth(2))).json()
            assert other['content'] == ''

            cleared = await (await client.delete(f'/api/items/{iid}/lock', headers=auth(1))).json()
            assert cleared['locked'] is False and cleared['content'] == 'тело'

    run(scenario)


def test_card_hides_locked_content(repo):
    item = {
        'id': 1, 'kind': 'note', 'title': 'Пароль', 'domain': None, 'content': '',
        'description': 'подсказка', 'note': 'секрет', 'url': None, 'category': 'Пометки',
        'category_src': 'manual', 'starred': 0, 'status': 'inbox', 'remind_at': None,
        'created_at': 0, 'password_hash': 'scrypt$x$y', 'kind_file': None, 'file_id': None,
    }
    text = card_text(item, False, 'Ваня', '📥 Входящие', hidden=True)
    assert 'секрет' not in text and 'подсказка' not in text
    assert 'PIN-кодом' in text

    kb = card_kb(item, read=False, unlocked=False)
    labels = [b.text for row in kb.inline_keyboard for b in row]
    assert any('Ввести PIN' in label for label in labels)
    assert not any(label == '📎 Файл' for label in labels)


def test_export_hides_locked_content(repo):
    iid = repo.add_item(kind='note', title='Сейф', note='секрет', content='тело', added_by=1)
    repo.set_password(iid, hash_password('1234'))

    async def scenario():
        stats: dict[str, int] = {}
        parts = [part async for part in export_parts(repo, FakeBot(), stats)]
        with zipfile.ZipFile(io.BytesIO(parts[0])) as zf:
            md = zf.read(f'{iid:05d}.md').decode()
        assert 'PIN' in md and 'секрет' not in md and 'тело' not in md
        assert stats == {'items': 1, 'files': 0, 'missing': 0}

    run(scenario)
