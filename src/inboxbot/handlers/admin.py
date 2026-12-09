import io
import json
import secrets
import zipfile
from datetime import date, datetime

from aiogram import Bot, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

from ..config import Settings
from ..repo import Repo, now
from ..ui import esc

router = Router(name='admin')
INVITE_TTL = 7 * 86400

HELP = """📥 <b>Инбокс</b>

Перешли сюда ссылку, текст, фото или файл — сохраню в общий список.
Категория определится сама: по хэштегу, домену, словам или типу файла.

<b>Разбор</b>
/inbox — непрочитанное
/all — всё
/star — избранное
/archive — архив
/cat имя — категория, /cats — список категорий
/s запрос — поиск
/read — текст статьи (или <code>/read id</code>)
/later 3d — напомнить через 3 дня

<b>Категории хэштегами</b>
<code>#фильмы</code> в сообщении положит запись в «Фильмы».
В карточке напиши хэштег категории, чтобы переложить её. <code>-#фильмы</code> — снимет категорию.

<b>Прочее</b>
/stats · /export · /members
Inline: <code>@{bot} запрос</code> — поиск из любого чата"""

OWNER_HELP = """

<b>Владелец</b>
/invite — ссылка-приглашение (7 дней, одноразовая)
/remove id — удалить участника"""


def is_owner(user: dict | None) -> bool:
    return user is not None and user['role'] == 'owner'


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    bot: Bot,
    repo: Repo,
    cfg: Settings,
    bot_username: str,
    user: dict | None,
) -> None:
    tg = message.from_user
    arg = command.args or ''
    if user is None and arg.startswith('invite_'):
        if not repo.consume_invite(arg.removeprefix('invite_'), tg.id):
            await message.answer('Ссылка недействительна, истекла или уже использована.')
            return
        repo.add_user(tg.id, tg.username, tg.full_name)
        user = repo.get_user(tg.id)
        if cfg.owner_id:
            await bot.send_message(cfg.owner_id, f'👋 {esc(tg.full_name)} присоединился к инбоксу')

    if user is None:
        await message.answer(
            f'🔒 Доступа нет. Попроси владельца прислать приглашение.\nТвой ID: <code>{tg.id}</code>'
        )
        return
    text = HELP + (OWNER_HELP if is_owner(user) else '')
    await message.answer(text.replace('{bot}', bot_username))


@router.message(Command('help'))
async def cmd_help(message: Message, bot_username: str, user: dict) -> None:
    text = HELP + (OWNER_HELP if is_owner(user) else '')
    await message.answer(text.replace('{bot}', bot_username))


@router.message(Command('app'))
async def cmd_app(message: Message, cfg: Settings) -> None:
    if not cfg.miniapp_url:
        await message.answer('Mini App не настроен: задай MINIAPP_URL в .env')
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text='📱 Открыть инбокс', web_app=WebAppInfo(url=cfg.miniapp_url))]]
    )
    await message.answer('Инбокс в приложении:', reply_markup=kb)


@router.message(Command('invite'))
async def cmd_invite(message: Message, repo: Repo, user: dict, bot_username: str) -> None:
    if not is_owner(user):
        await message.answer('Приглашать может только владелец.')
        return
    token = secrets.token_urlsafe(9)
    repo.create_invite(token, user['tg_id'], now() + INVITE_TTL)
    await message.answer(
        f'🔗 Приглашение на 7 дней, одноразовое:\nhttps://t.me/{bot_username}?start=invite_{token}'
    )


@router.message(Command('members'))
async def cmd_members(message: Message, repo: Repo) -> None:
    lines = []
    for u in repo.list_users():
        icon = '👑' if u['role'] == 'owner' else '👤'
        lines.append(f"{icon} {esc(u['name'] or u['username'] or '?')} · <code>{u['tg_id']}</code>")
    await message.answer('<b>Участники</b>\n' + '\n'.join(lines))


@router.message(Command('remove'))
async def cmd_remove(message: Message, command: CommandObject, repo: Repo, user: dict) -> None:
    if not is_owner(user):
        await message.answer('Удалять может только владелец.')
        return
    raw = (command.args or '').strip()
    if not raw.isdigit():
        await message.answer('Использование: <code>/remove 123456789</code> (ID из /members)')
        return
    target = repo.get_user(int(raw))
    if target is None:
        await message.answer('Такого участника нет.')
        return
    if target['role'] == 'owner':
        await message.answer('Владельца удалить нельзя.')
        return
    repo.remove_user(target['tg_id'])
    await message.answer(f"Удалил {esc(target['name'] or raw)}.")


@router.message(Command('stats'))
async def cmd_stats(message: Message, repo: Repo, user: dict) -> None:
    s = repo.stats(user['tg_id'])
    lines = [
        '📊 <b>Статистика</b>',
        f"Всего: {s['total']} · входящих: {s['inbox']} · архив: {s['archived']} · ★ {s['starred']}",
        f"За неделю добавлено: {s['week']}",
        f"Непрочитано тобой: {s['unread_me']}",
        f"Участников: {s['users']}",
    ]
    if s['oldest']:
        o = s['oldest']
        lines.append(f"Самое старое непрочитанное: {esc(o['title'][:80])} (#{o['id']})")
    if s['domains']:
        top = ', '.join(f"{esc(d['domain'])} ({d['n']})" for d in s['domains'])
        lines.append(f'Топ доменов: {top}')
    await message.answer('\n'.join(lines))


def render_markdown(item: dict, added_by: str) -> str:
    def q(value) -> str:
        return json.dumps(value if value is not None else '', ensure_ascii=False)

    front = [
        '---',
        f"id: {item['id']}",
        f"kind: {item['kind']}",
        f'title: {q(item["title"])}',
        f'url: {q(item["url"])}',
        f'added_by: {q(added_by)}',
        f"created: {datetime.fromtimestamp(item['created_at']).isoformat(timespec='minutes')}",
        f"status: {item['status']}",
        f'category: {q(item["category"])}',
        f"starred: {str(bool(item['starred'])).lower()}",
        '---',
        '',
    ]
    parts = [p.strip() for p in (item['description'], item['note'], item['content']) if p and p.strip()]
    return '\n'.join(front) + '\n\n'.join(parts) + '\n'


@router.message(Command('export'))
async def cmd_export(message: Message, repo: Repo) -> None:
    items = repo.all_items()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for item in items:
            zf.writestr(f"{item['id']:05d}.md", render_markdown(item, repo.user_name(item['added_by'])))
    await message.answer_document(
        BufferedInputFile(buf.getvalue(), filename=f'inbox-{date.today().isoformat()}.zip'),
        caption=f'📦 Экспорт: {len(items)} шт.',
    )
