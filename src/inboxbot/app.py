import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo

from .access import AccessMiddleware
from .classify import load_rules, migrate_legacy_tags
from .config import Settings
from .db import connect
from .handlers import routers
from .jobs import run_jobs
from .repo import Repo, set_shared_reads
from .storage import set_root
from .transcribe import set_model_dir
from .web.server import start_api, versioned_url

COMMANDS = [
    BotCommand(command='inbox', description='Разобрать'),
    BotCommand(command='all', description='Всё'),
    BotCommand(command='star', description='Избранное'),
    BotCommand(command='archive', description='Архив'),
    BotCommand(command='s', description='Поиск: /s запрос'),
    BotCommand(command='cats', description='Категории'),
    BotCommand(command='cat', description='Открыть категорию'),
    BotCommand(command='read', description='Читать текст статьи'),
    BotCommand(command='later', description='Напомнить: /later 3d'),
    BotCommand(command='stats', description='Статистика'),
    BotCommand(command='export', description='Экспорт в zip'),
    BotCommand(command='members', description='Участники'),
    BotCommand(command='app', description='Открыть Mini App'),
    BotCommand(command='web', description='Вход в браузере'),
    BotCommand(command='help', description='Справка'),
]


async def run() -> None:
    cfg = Settings()
    logging.basicConfig(
        level=cfg.log_level,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s',
    )
    repo = Repo(connect(cfg.db_path))
    set_shared_reads(cfg.shared_reads)
    if cfg.shared_reads:
        repo.migrate_reads_to_shared()
    if cfg.owner_id:
        repo.ensure_owner(cfg.owner_id)

    bot = Bot(cfg.bot_token.get_secret_value(), default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    me = await bot.get_me()

    rules = load_rules()
    migrate_legacy_tags(repo, rules)
    set_model_dir(cfg.data_dir / 'models')
    set_root(cfg.data_dir / 'files')
    dp = Dispatcher(repo=repo, cfg=cfg, bot_username=me.username, rules=rules)
    middleware = AccessMiddleware(repo)
    dp.message.middleware(middleware)
    dp.callback_query.middleware(middleware)
    dp.inline_query.middleware(middleware)
    dp.include_routers(*routers)

    await bot.set_my_commands(COMMANDS)
    if cfg.miniapp_url:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text='Полка', web_app=WebAppInfo(url=versioned_url(cfg.miniapp_url)))
        )
    job = asyncio.create_task(run_jobs(bot, repo, cfg))
    api = await start_api(
        repo,
        cfg.bot_token.get_secret_value(),
        cfg.api_host,
        cfg.api_port,
        bot=bot,
        rules=rules,
        tz=cfg.timezone,
        bot_username=me.username or '',
        cookie_secure=cfg.cookie_secure,
    )
    logging.getLogger(__name__).info('started as @%s, owner=%s', me.username, cfg.owner_id or 'not set')
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        job.cancel()
        await api.cleanup()
        await bot.session.close()


def main() -> None:
    asyncio.run(run())
