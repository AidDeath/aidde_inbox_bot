import hashlib
import logging
from pathlib import Path

from aiogram import Bot
from aiohttp import web

from ..classify import Rules, load_rules
from ..repo import Repo
from .api import err, register
from .auth import InitDataError, validate_init_data
from .keys import BOT, REPO, RULES, TZ, USER
from .ratelimit import RateLimiter

log = logging.getLogger(__name__)

WEBAPP_DIR = Path(__file__).resolve().parent.parent / 'webapp'
MAX_BODY = 64 * 1024
REQUESTS_PER_MINUTE = 120
PUBLIC_PATHS = {'/api/health'}
ASSETS = ('index.html', 'app.js', 'api.js', 'style.css')


def assets_version() -> str:
    stamps = []
    for name in ASSETS:
        st = (WEBAPP_DIR / name).stat()
        stamps.append(f'{name}:{st.st_size}:{int(st.st_mtime)}')
    return hashlib.sha1('|'.join(stamps).encode()).hexdigest()[:10]


def create_app(
    repo: Repo,
    bot_token: str,
    bot: Bot | None = None,
    rules: Rules | None = None,
    rate_limit: int = REQUESTS_PER_MINUTE,
    tz: str = 'UTC',
) -> web.Application:
    limiter = RateLimiter(rate_limit, 60)

    @web.middleware
    async def auth(request: web.Request, handler):
        if not request.path.startswith('/api/') or request.path in PUBLIC_PATHS:
            return await handler(request)

        header = request.headers.get('Authorization', '')
        if not header.startswith('tma '):
            return err(401, 'нужна авторизация Mini App')
        try:
            data = validate_init_data(header[4:], bot_token)
        except InitDataError as exc:
            return err(401, str(exc))

        tg_id = int(data['user']['id'])
        user = request.app[REPO].get_user(tg_id)
        if user is None:
            return err(403, 'нет доступа к инбоксу')
        if not limiter.allow(tg_id):
            return err(429, 'слишком много запросов, подожди минуту')

        request[USER] = user
        return await handler(request)

    async def health(_: web.Request) -> web.Response:
        return web.json_response({'ok': True})

    async def me(request: web.Request) -> web.Response:
        user = request[USER]
        return web.json_response(
            {'tg_id': user['tg_id'], 'name': user['name'], 'username': user['username'], 'role': user['role']}
        )

    async def index(_: web.Request) -> web.Response:
        html = (WEBAPP_DIR / 'index.html').read_text(encoding='utf-8')
        return web.Response(text=html.replace('__V__', assets_version()), content_type='text/html')

    @web.middleware
    async def no_stale_cache(request: web.Request, handler):
        resp = await handler(request)
        if not request.path.startswith('/api/') and resp.status < 400:
            # Статика должна перепроверяться: иначе Telegram держит старый app.js.
            resp.headers.setdefault('Cache-Control', 'no-cache')
        return resp

    app = web.Application(middlewares=[no_stale_cache, auth], client_max_size=MAX_BODY)
    app[REPO] = repo
    app[BOT] = bot
    app[RULES] = rules or load_rules()
    app[TZ] = tz
    app.router.add_get('/api/health', health)
    app.router.add_get('/api/me', me)
    register(app)
    app.router.add_get('/', index)
    app.router.add_static('/', WEBAPP_DIR, show_index=False)
    return app


async def start_api(
    repo: Repo,
    bot_token: str,
    host: str,
    port: int,
    bot: Bot | None = None,
    rules: Rules | None = None,
    tz: str = 'UTC',
) -> web.AppRunner:
    runner = web.AppRunner(create_app(repo, bot_token, bot=bot, rules=rules, tz=tz))
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    log.info('API listening on %s:%s', host, port)
    return runner


def versioned_url(base: str) -> str:
    """Добавляет версию к адресу Mini App, чтобы Telegram не показывал старую страницу из кеша."""
    if not base:
        return base
    sep = '&' if '?' in base else '?'
    return f'{base}{sep}v={assets_version()}'
