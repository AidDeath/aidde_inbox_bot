from collections.abc import Awaitable, Callable
from typing import Any

from aiogram.dispatcher.middlewares.base import BaseMiddleware
from aiogram.types import CallbackQuery, InlineQuery, Message, TelegramObject

from .repo import Repo


class AccessMiddleware(BaseMiddleware):
    def __init__(self, repo: Repo) -> None:
        self.repo = repo

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg = data.get('event_from_user')
        if tg is None:
            return None

        if isinstance(event, Message) and event.chat.type != 'private':
            return None

        is_start = isinstance(event, Message) and bool(event.text) and event.text.startswith('/start')
        user = self.repo.get_user(tg.id)
        data['user'] = user

        if user is None and not is_start:
            if isinstance(event, CallbackQuery):
                await event.answer('Нет доступа', show_alert=True)
            elif isinstance(event, Message):
                await event.answer('🔒 Нет доступа. Попроси приглашение у владельца.')
            elif isinstance(event, InlineQuery):
                await event.answer([], cache_time=1)
            return None

        if user is not None:
            self.repo.touch_user(tg.id, tg.username, tg.full_name)
        return await handler(event, data)
