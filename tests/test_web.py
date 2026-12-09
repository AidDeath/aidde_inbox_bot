import asyncio
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl, urlencode

import pytest
from aiohttp.test_utils import TestClient, TestServer

from inboxbot.db import connect
from inboxbot.repo import Repo
from inboxbot.web.auth import InitDataError, validate_init_data
from inboxbot.web.ratelimit import RateLimiter
from inboxbot.web.server import create_app

TOKEN = '123:TEST_TOKEN'


def sign(fields: dict, token: str = TOKEN) -> str:
    check = '\n'.join(f'{k}={v}' for k, v in sorted(fields.items()))
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    digest = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode({**fields, 'hash': digest})


def init_data(user_id: int, auth_date: int, token: str = TOKEN) -> str:
    user = json.dumps({'id': user_id, 'first_name': 'Ваня'}, ensure_ascii=False)
    return sign({'auth_date': str(auth_date), 'user': user}, token)


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'web.db'))
    r.add_user(1, 'vanya', 'Ваня')
    return r


def test_valid_init_data_returns_user():
    user = validate_init_data(init_data(1, 1000), TOKEN, now=1000)
    assert user['user']['id'] == 1


def test_wrong_token_is_rejected():
    with pytest.raises(InitDataError, match='подпись'):
        validate_init_data(init_data(1, 1000, token='other'), TOKEN, now=1000)


def test_tampered_user_is_rejected():
    user_for_one = json.dumps({'id': 1, 'first_name': 'Ваня'}, ensure_ascii=False)
    user_for_two = json.dumps({'id': 2, 'first_name': 'Ваня'}, ensure_ascii=False)
    signed = dict(parse_qsl(sign({'auth_date': '1000', 'user': user_for_one})))
    tampered = urlencode({'auth_date': '1000', 'user': user_for_two, 'hash': signed['hash']})
    with pytest.raises(InitDataError, match='подпись'):
        validate_init_data(tampered, TOKEN, now=1000)


def test_old_init_data_is_rejected():
    with pytest.raises(InitDataError, match='устарели'):
        validate_init_data(init_data(1, 1000), TOKEN, now=1000 + 86401)


def test_missing_hash_is_rejected():
    with pytest.raises(InitDataError, match='подписи'):
        validate_init_data('auth_date=1000', TOKEN, now=1000)


def test_rate_limiter_window():
    limiter = RateLimiter(limit=2, window=60)
    assert limiter.allow('a', now=0)
    assert limiter.allow('a', now=1)
    assert not limiter.allow('a', now=2)
    assert limiter.allow('a', now=61)


def test_api_requires_membership_and_signature(repo):
    async def scenario():
        now = int(time.time())
        app = create_app(repo, TOKEN)
        async with TestClient(TestServer(app)) as client:
            assert (await client.get('/api/health')).status == 200
            assert (await client.get('/api/me')).status == 401

            wrong_token = {'Authorization': 'tma ' + init_data(1, now, token='other')}
            assert (await client.get('/api/me', headers=wrong_token)).status == 401

            stranger = {'Authorization': 'tma ' + init_data(999, now)}
            assert (await client.get('/api/me', headers=stranger)).status == 403

            member = {'Authorization': 'tma ' + init_data(1, now)}
            resp = await client.get('/api/me', headers=member)
            assert resp.status == 200
            body = await resp.json()
            assert body['name'] == 'Ваня' and body['role'] == 'member'

    asyncio.run(scenario())
