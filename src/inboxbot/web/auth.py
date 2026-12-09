import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

MAX_AGE = 86400
MAX_FUTURE_SKEW = 300


class InitDataError(Exception):
    pass


def validate_init_data(init_data: str, bot_token: str, now: int | None = None) -> dict:
    """Проверяет подпись initData из Mini App по схеме Telegram и возвращает пользователя."""
    fields = dict(parse_qsl(init_data, keep_blank_values=True))
    received = fields.pop('hash', None)
    if not received:
        raise InitDataError('нет подписи')

    check = '\n'.join(f'{k}={v}' for k, v in sorted(fields.items()))
    secret = hmac.new(b'WebAppData', bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        raise InitDataError('подпись неверна')

    now = int(time.time()) if now is None else now
    try:
        auth_date = int(fields.get('auth_date', ''))
    except ValueError as exc:
        raise InitDataError('нет даты авторизации') from exc
    if now - auth_date > MAX_AGE or auth_date - now > MAX_FUTURE_SKEW:
        raise InitDataError('данные устарели, открой Mini App заново')

    try:
        user = json.loads(fields.get('user', 'null'))
    except json.JSONDecodeError as exc:
        raise InitDataError('некорректный пользователь') from exc
    if not isinstance(user, dict) or 'id' not in user:
        raise InitDataError('нет пользователя')
    return {'user': user, 'auth_date': auth_date}
