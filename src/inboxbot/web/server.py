import logging

from aiohttp import web

from ..repo import Repo
from .auth import InitDataError, validate_init_data
from .ratelimit import RateLimiter

log = logging.getLogger(__name__)
USER_KEY = web.RequestKey('user', dict)

MAX_BODY = 64 * 1024
REQUESTS_PER_MINUTE = 120
PUBLIC_PATHS = {'/api/health'}


def _error(status: int, message: str) -> web.Response:
    return web.json_response({'error': message}, status=status)


def create_app(repo: Repo, bot_token: str, rate_limit: int = REQUESTS_PER_MINUTE) -> web.Application:
    limiter = RateLimiter(rate_limit, 60)

    @web.middleware
    async def auth(request: web.Request, handler):
        if not request.path.startswith('/api/') or request.path in PUBLIC_PATHS:
            return await handler(request)

        header = request.headers.get('Authorization', '')
        if not header.startswith('tma '):
            return _error(401, 'нужна авторизация Mini App')
        try:
            data = validate_init_data(header[4:], bot_token)
        except InitDataError as exc:
            return _error(401, str(exc))

        tg_id = int(data['user']['id'])
        user = repo.get_user(tg_id)
        if user is None:
            return _error(403, 'нет доступа к инбоксу')
        if not limiter.allow(tg_id):
            return _error(429, 'слишком много запросов, подожди минуту')

        request[USER_KEY] = user
        return await handler(request)

    async def health(_: web.Request) -> web.Response:
        return web.json_response({'ok': True})

    async def me(request: web.Request) -> web.Response:
        user = request[USER_KEY]
        return web.json_response(
            {'tg_id': user['tg_id'], 'name': user['name'], 'username': user['username'], 'role': user['role']}
        )

    app = web.Application(middlewares=[auth], client_max_size=MAX_BODY)
    app.router.add_get('/api/health', health)
    app.router.add_get('/api/me', me)
    return app


async def start_api(repo: Repo, bot_token: str, host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(create_app(repo, bot_token))
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    log.info('API listening on %s:%s', host, port)
    return runner
