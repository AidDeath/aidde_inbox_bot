import asyncio
import hashlib
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

from inboxbot.db import connect
from inboxbot.repo import Repo
from inboxbot.web.server import create_app


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'login.db'))
    r.add_user(1, 'vanya', 'Ваня')
    return r


def make_token(repo, uid=1, ttl=600):
    raw = 'test-token-123'
    repo.create_login_token(hashlib.sha256(raw.encode()).hexdigest(), uid, ttl)
    return raw


def test_info_is_public(repo):
    async def scenario():
        async with TestClient(TestServer(create_app(repo, 'x', bot_username='my_bot'))) as client:
            body = await (await client.get('/api/info')).json()
            assert body['bot_username'] == 'my_bot'

    asyncio.run(scenario())


def test_login_sets_cookie_and_opens_api(repo):
    raw = make_token(repo)

    async def scenario():
        app = create_app(repo, 'x', cookie_secure=False)
        async with TestClient(TestServer(app)) as client:
            assert (await client.get('/api/meta')).status == 401

            resp = await client.get(f'/auth/{raw}', allow_redirects=False)
            assert resp.status == 302
            assert 'inbox_session' in resp.headers['Set-Cookie']

            meta = await client.get('/api/meta')
            assert meta.status == 200
            assert (await meta.json())['me']['name'] == 'Ваня'

            # Повторный переход с живой сессией просто ведёт в приложение.
            again = await client.get(f'/auth/{raw}', allow_redirects=False)
            assert again.status == 302

    asyncio.run(scenario())


def test_expired_and_unknown_tokens_are_rejected(repo):
    raw = make_token(repo, ttl=-1)

    async def scenario():
        app = create_app(repo, 'x', cookie_secure=False)
        async with TestClient(TestServer(app)) as client:
            assert (await client.get(f'/auth/{raw}', allow_redirects=False)).status == 403
            assert (await client.get('/auth/nope', allow_redirects=False)).status == 403

    asyncio.run(scenario())


def test_member_removed_after_login_loses_access(repo):
    raw = make_token(repo)

    async def scenario():
        app = create_app(repo, 'x', cookie_secure=False)
        async with TestClient(TestServer(app)) as client:
            await client.get(f'/auth/{raw}', allow_redirects=False)
            assert (await client.get('/api/meta')).status == 200
            repo.remove_user(1)
            assert (await client.get('/api/meta')).status == 403

    asyncio.run(scenario())


def test_web_link_points_to_funnel(repo):
    from inboxbot.config import Settings
    from inboxbot.handlers.admin import create_web_link

    cfg = Settings(bot_token='x', miniapp_url='https://example.ts.net')
    link = create_web_link(repo, cfg, 1)
    assert link.startswith('https://example.ts.net/auth/')
    assert '?v=' not in link


def test_web_link_tolerates_trailing_slash(repo):
    from inboxbot.config import Settings
    from inboxbot.handlers.admin import create_web_link

    cfg = Settings(bot_token='x', miniapp_url='https://example.ts.net/')
    link = create_web_link(repo, cfg, 1)
    assert '//auth/' not in link.replace('https://', '')
    assert link.count('/auth/') == 1


def test_versioned_url_strips_trailing_slash():
    from inboxbot.web.server import versioned_url

    assert versioned_url('https://example.ts.net/').startswith('https://example.ts.net?v=')


def test_used_token_without_session_is_rejected(repo):
    raw = make_token(repo)

    async def scenario():
        app = create_app(repo, 'x', cookie_secure=False)
        async with TestClient(TestServer(app)) as client:
            assert (await client.get(f'/auth/{raw}', allow_redirects=False)).status == 302
            client.session.cookie_jar.clear()
            assert (await client.get(f'/auth/{raw}', allow_redirects=False)).status == 403

    asyncio.run(scenario())
