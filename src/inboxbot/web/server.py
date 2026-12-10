import hashlib
import logging
import secrets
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
MAX_BODY = 21 * 1024 * 1024  # загрузка файлов до 20 МБ плюс запас на multipart
REQUESTS_PER_MINUTE = 120
PUBLIC_PATHS = {'/api/health', '/api/info'}
COOKIE_NAME = 'inbox_session'
SESSION_TTL = 30 * 86400
LOGIN_TTL = 10 * 60


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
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
    bot_username: str = '',
    cookie_secure: bool = True,
) -> web.Application:
    limiter = RateLimiter(rate_limit, 60)

    @web.middleware
    async def auth(request: web.Request, handler):
        if not request.path.startswith('/api/') or request.path in PUBLIC_PATHS:
            return await handler(request)

        repo: Repo = request.app[REPO]
        header = request.headers.get('Authorization', '')
        user = None
        if header.startswith('tma '):
            try:
                data = validate_init_data(header[4:], bot_token)
            except InitDataError as exc:
                return err(401, str(exc))
            tg_id = int(data['user']['id'])
            user = repo.get_user(tg_id)
        else:
            cookie = request.cookies.get(COOKIE_NAME)
            if cookie:
                session = repo.get_session(_token_hash(cookie))
                if session:
                    user = repo.get_user(session['user_id'])
                    if user is None:
                        return err(403, 'нет доступа к инбоксу')
            if user is None:
                return err(401, 'нужен вход через Telegram: отправь боту /web')
        if user is None:
            return err(403, 'нет доступа к инбоксу')
        if not limiter.allow(user['tg_id']):
            return err(429, 'слишком много запросов, подожди минуту')

        request[USER] = user
        return await handler(request)

    async def health(_: web.Request) -> web.Response:
        return web.json_response({'ok': True})

    async def login(request: web.Request) -> web.Response:
        repo: Repo = request.app[REPO]
        uid = repo.consume_login_token(_token_hash(request.match_info['token']))
        if uid is None:
            cookie = request.cookies.get(COOKIE_NAME)
            session = repo.get_session(_token_hash(cookie)) if cookie else None
            if session and repo.get_user(session['user_id']):
                raise web.HTTPFound('/')
            return web.Response(
                text='Ссылка для входа недействительна или истекла. Отправь боту /web ещё раз.',
                content_type='text/plain',
                status=403,
            )
        raw = secrets.token_urlsafe(32)
        repo.create_session(_token_hash(raw), uid, SESSION_TTL)
        response = web.HTTPFound('/')
        response.set_cookie(
            COOKIE_NAME,
            raw,
            max_age=SESSION_TTL,
            httponly=True,
            secure=cookie_secure,
            samesite='Lax',
            path='/',
        )
        raise response

    async def info(_: web.Request) -> web.Response:
        return web.json_response({'bot_username': bot_username})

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
    app.router.add_get('/api/info', info)
    app.router.add_get('/api/me', me)
    app.router.add_get('/auth/{token}', login)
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
    bot_username: str = '',
    cookie_secure: bool = True,
) -> web.AppRunner:
    runner = web.AppRunner(
        create_app(
            repo,
            bot_token,
            bot=bot,
            rules=rules,
            tz=tz,
            bot_username=bot_username,
            cookie_secure=cookie_secure,
        )
    )
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    log.info('API listening on %s:%s', host, port)
    return runner


def versioned_url(base: str) -> str:
    """Добавляет версию к адресу Mini App, чтобы Telegram не показывал старую страницу из кеша."""
    if not base:
        return base
    base = base.rstrip('/')
    sep = '&' if '?' in base else '?'
    return f'{base}{sep}v={assets_version()}'
