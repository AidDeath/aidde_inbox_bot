import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .config import Settings
from .repo import Repo, now
from .ui import ago, esc, reminder_kb, reminder_text, trunc

log = logging.getLogger(__name__)
FORGOTTEN_AFTER = 30 * 86400
TICK = 60


def build_digest(repo: Repo, uid: int) -> tuple[str, InlineKeyboardMarkup | None]:
    unread = repo.list_ids('inbox', '', uid)
    oldest = list(reversed(unread))[:3]
    forgotten = repo.forgotten_item(now() - FORGOTTEN_AFTER)

    lines = ['☀️ <b>Дайджест</b>', f'Непрочитанного: <b>{len(unread)}</b>']
    rows = []
    if oldest:
        lines += ['', 'Ждут дольше всех:']
        for iid in oldest:
            item = repo.get_item(iid)
            lines.append(f"• {esc(trunc(item['title'], 80))} · {ago(item['created_at'])}")
            rows.append([InlineKeyboardButton(text=trunc(item['title'], 40), callback_data=f'o:{iid}')])
    if forgotten:
        lines += ['', f"🕰 Забытое: {esc(trunc(forgotten['title'], 80))} · {ago(forgotten['created_at'])}"]
        rows.append([InlineKeyboardButton(text='🕰 Открыть забытое', callback_data=f"o:{forgotten['id']}")])
    if not unread and not forgotten:
        lines.append('Всё разобрано 🎉')
    return '\n'.join(lines), (InlineKeyboardMarkup(inline_keyboard=rows) if rows else None)


async def _send(bot: Bot, chat_id: int, text: str, kb: InlineKeyboardMarkup | None = None) -> None:
    try:
        await bot.send_message(chat_id, text, reply_markup=kb)
    except TelegramForbiddenError:
        log.info('user %s has blocked the bot', chat_id)


async def tick(bot: Bot, repo: Repo, cfg: Settings) -> None:
    for item in repo.due_reminders(now()):
        repo.set_remind(item['id'], None)
        target = repo.get_user(item['remind_by'] or item['added_by'])
        if target is None:
            target = next((u for u in repo.list_users() if u['role'] == 'owner'), None) or repo.get_user(
                item['added_by']
            )
        if target is None:
            continue
        await _send(bot, target['tg_id'], reminder_text(item, repo.user_name(item['added_by'])), reminder_kb(item['id']))

    local = datetime.now(ZoneInfo(cfg.timezone))
    today = local.date().isoformat()
    if local.hour >= cfg.digest_hour and repo.get_meta('digest_date') != today:
        repo.set_meta('digest_date', today)
        for user in repo.list_users():
            text, kb = build_digest(repo, user['tg_id'])
            await _send(bot, user['tg_id'], text, kb)


async def run_jobs(bot: Bot, repo: Repo, cfg: Settings) -> None:
    while True:
        try:
            await tick(bot, repo, cfg)
        except Exception:
            log.exception('scheduled job failed')
        await asyncio.sleep(TICK)
