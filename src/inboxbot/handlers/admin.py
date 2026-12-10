import hashlib
import secrets
from datetime import date

from aiogram import Bot, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Message,
    WebAppInfo,
)

from ..config import Settings
from ..export import export_parts
from ..web.server import versioned_url
from ..repo import Repo, now
from ..ui import esc

router = Router(name='admin')
INVITE_TTL = 7 * 86400
WEB_LINK_TTL = 10 * 60


def create_web_link(repo: Repo, cfg: Settings, uid: int) -> str:
    token = secrets.token_urlsafe(24)
    repo.create_login_token(hashlib.sha256(token.encode()).hexdigest(), uid, WEB_LINK_TTL)
    base = versioned_url(cfg.miniapp_url).split('?')[0].rstrip('/')
    return f'{base}/auth/{token}'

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
/web — ссылка для входа в браузере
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
    if arg == 'web' and cfg.miniapp_url:
        await message.answer(
            f'Вход в браузере (ссылка на 10 минут, одноразовая):\n{create_web_link(repo, cfg, tg.id)}',
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        return
    text = HELP + (OWNER_HELP if is_owner(user) else '')
    await message.answer(text.replace('{bot}', bot_username))


@router.message(Command('help'))
async def cmd_help(message: Message, bot_username: str, user: dict) -> None:
    text = HELP + (OWNER_HELP if is_owner(user) else '')
    await message.answer(text.replace('{bot}', bot_username))


@router.message(Command('web'))
async def cmd_web(message: Message, repo: Repo, cfg: Settings, user: dict) -> None:
    if not cfg.miniapp_url:
        await message.answer('Mini App не настроен: задай MINIAPP_URL в .env')
        return
    link = create_web_link(repo, cfg, user['tg_id'])
    await message.answer(
        f'Ссылка для входа в браузере, 10 минут и одноразовая:\n{link}\n\n'
        'После входа браузер работает как обычное приложение.',
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )


@router.message(Command('app'))
async def cmd_app(message: Message, cfg: Settings, user: dict) -> None:
    if not cfg.miniapp_url:
        await message.answer('Mini App не настроен: задай MINIAPP_URL в .env')
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text='📱 Открыть инбокс', web_app=WebAppInfo(url=versioned_url(cfg.miniapp_url)))]
        ]
    )
    text = 'Инбокс в приложении:'
    if is_owner(user):
        text += (
            '\n\nКнопка «Открыть» в профиле бота настраивается только в @BotFather:\n'
            '/mybots → твой бот → Bot Settings → Configure Mini App → Enable Mini App\n'
            f'URL: <code>{versioned_url(cfg.miniapp_url)}</code>\n'
            'Для короткой ссылки вида t.me/бот/app задай там же имя приложения.'
        )
    await message.answer(text, reply_markup=kb)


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


@router.message(Command('export'))
async def cmd_export(message: Message, bot: Bot, repo: Repo) -> None:
    status = await message.answer('📦 Собираю экспорт, это может занять несколько минут…')
    stats: dict[str, int] = {}
    parts = 0
    async for data in export_parts(repo, bot, stats):
        parts += 1
        await message.answer_document(
            BufferedInputFile(data, filename=f'inbox-{date.today().isoformat()}-{parts}.zip'),
            caption=f'📦 Часть {parts}',
        )
    await status.edit_text(
        f"📦 Готово: записей {stats['items']}, файлов {stats['files']}, частей {parts}."
        + (f" Не скачано файлов: {stats['missing']} (лимит Bot API 20 МБ или файл удалён)." if stats['missing'] else '')
    )
