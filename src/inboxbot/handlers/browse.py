from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram.filters import Command, CommandObject
from aiogram.types import (
    CallbackQuery,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
)

from ..config import Settings
from .. import storage
from ..reminders import parse_reminder
from ..repo import Repo, now
from ..ui import (
    card,
    confirm_kb,
    current_item_id,
    edit_prompt,
    fmt_ts,
    parse_duration,
    picker_kb,
    lock_menu_kb,
    read_page,
    refresh_message,
    remind_pick_kb,
    reminder_kb,
    reminder_text,
)

router = Router(name='browse')
REMIND_DEFAULT = 3 * 86400
FILE_KINDS = {'photo', 'document', 'video', 'voice', 'audio', 'video_note', 'animation'}


async def drop_aux(bot: Bot, repo: Repo, uid: int) -> None:
    """Удаляет служебные сообщения пользователя (файлы, текст статьи, приглашение к правке)."""
    view = repo.get_view(uid)
    if not view:
        return
    for mid in str(view['aux_msg_id'] or '').split(','):
        if not mid:
            continue
        try:
            await bot.delete_message(view['chat_id'], int(mid))
        except TelegramBadRequest:
            pass
    repo.set_aux(uid, None)
    repo.set_edit(uid, None)
    repo.set_remind_input(uid, None)
    repo.set_lock_input(uid, None, None)


async def open_view(
    message: Message, bot: Bot, repo: Repo, uid: int, mode: str, arg: str = '', pos: int = 0
) -> None:
    await drop_aux(bot, repo, uid)
    old = repo.get_view(uid)
    if old and old['card_msg_id']:
        try:
            await bot.delete_message(old['chat_id'], old['card_msg_id'])
        except TelegramBadRequest:
            pass
    repo.set_view(uid, mode, arg, pos, message.chat.id)
    text, kb, _ = card(repo, uid, repo.get_view(uid), rules)
    sent = await message.answer(text, reply_markup=kb)
    repo.set_card_msg(uid, message.chat.id, sent.message_id)


@router.message(Command('inbox'))
async def cmd_inbox(message: Message, bot: Bot, repo: Repo, user: dict) -> None:
    await open_view(message, bot, repo, user['tg_id'], 'inbox')


@router.message(Command('all'))
async def cmd_all(message: Message, bot: Bot, repo: Repo, user: dict) -> None:
    await open_view(message, bot, repo, user['tg_id'], 'all')


@router.message(Command('star'))
async def cmd_star(message: Message, bot: Bot, repo: Repo, user: dict) -> None:
    await open_view(message, bot, repo, user['tg_id'], 'star')


@router.message(Command('archive'))
async def cmd_archive(message: Message, bot: Bot, repo: Repo, user: dict) -> None:
    await open_view(message, bot, repo, user['tg_id'], 'archive')


@router.message(Command('cats'))
async def cmd_cats(message: Message, repo: Repo, rules) -> None:
    counts = repo.category_counts()
    if not counts:
        await message.answer('Категорий пока нет. Они появятся при захвате или можно выбрать кнопкой 📂.')
        return
    lines = [f"{rules.icon(c['name']) or '📂'} {c['name']} — {c['n']}" for c in counts]
    await message.answer('📂 <b>Категории</b>\n' + '\n'.join(lines) + '\n\nОткрыть: /cat имя')


@router.message(Command('cat'))
async def cmd_cat(message: Message, command: CommandObject, bot: Bot, repo: Repo, rules, user: dict) -> None:
    name = (command.args or '').strip()
    if not name:
        await cmd_cats(message, repo, rules)
        return
    if not repo.list_ids('cat', name, user['tg_id']):
        await message.answer(f'В категории «{name}» пока пусто. Список: /cats')
        return
    await open_view(message, bot, repo, user['tg_id'], 'cat', name)


@router.message(Command('s'))
async def cmd_search(message: Message, command: CommandObject, bot: Bot, repo: Repo, user: dict) -> None:
    query = (command.args or '').strip()
    if not query:
        await message.answer('Использование: <code>/s запрос</code>')
        return
    if not repo.search_ids(query):
        await message.answer('Ничего не нашёл.')
        return
    await open_view(message, bot, repo, user['tg_id'], 'search', query)


@router.message(Command('later'))
async def cmd_later(message: Message, command: CommandObject, repo: Repo, user: dict) -> None:
    secs = parse_duration(command.args or '')
    iid = current_item_id(repo, user['tg_id'])
    if not secs or iid is None:
        await message.answer('Использование: <code>/later 3d</code> (h, d, w). Сначала открой карточку через /inbox.')
        return
    repo.set_remind(iid, now() + secs)
    await message.answer(f'⏰ Напомню про #{iid}: {fmt_ts(now() + secs)}')


@router.message(Command('remind'))
async def cmd_remind(message: Message, command: CommandObject, repo: Repo, cfg: Settings, user: dict) -> None:
    uid = user['tg_id']
    iid = current_item_id(repo, uid)
    if iid is None:
        await message.answer('Сначала открой карточку через /inbox.')
        return
    text = (command.args or '').strip()
    if not text:
        now_dt = datetime.now(ZoneInfo(cfg.timezone))
        await message.answer('⏰ Когда напомнить?', reply_markup=remind_pick_kb(iid, now_dt))
        return
    target = parse_reminder(text, datetime.now(ZoneInfo(cfg.timezone)))
    if target is None:
        await message.answer('Не понял время. Примеры: «завтра в 9», «через 2 часа», «12.03 14:00».')
        return
    repo.set_remind(iid, int(target.timestamp()), 'manual', uid)
    await message.answer(f'⏰ Напомню: {fmt_ts(int(target.timestamp()))}')


@router.message(Command('read'))
async def cmd_read(message: Message, command: CommandObject, bot: Bot, repo: Repo, user: dict) -> None:
    arg = (command.args or '').strip()
    iid = int(arg) if arg.isdigit() else current_item_id(repo, user['tg_id'])
    item = repo.get_item(iid) if iid else None
    if not item or not item['content']:
        await message.answer('Нет извлечённого текста. Открой карточку ссылки или укажи id: <code>/read 12</code>')
        return
    await drop_aux(bot, repo, user['tg_id'])
    text, kb = read_page(item, 0)
    sent = await message.answer(text, reply_markup=kb)
    repo.set_aux(user['tg_id'], sent.message_id)


@router.message(Command('cancel'))
async def cmd_cancel(message: Message, bot: Bot, repo: Repo, user: dict) -> None:
    view = repo.get_view(user['tg_id'])
    if view and view['edit_item']:
        await drop_aux(bot, repo, user['tg_id'])


async def send_file(bot: Bot, chat_id: int, item: dict):
    return await getattr(bot, f"send_{item['kind']}")(chat_id, item['file_id'])


ALBUM_MEDIA = {'photo': InputMediaPhoto, 'video': InputMediaVideo, 'audio': InputMediaAudio}


async def send_album(bot: Bot, chat_id: int, files: list[dict]) -> list[int]:
    sent: list[int] = []
    for start in range(0, len(files), 10):
        chunk = files[start : start + 10]
        media = [ALBUM_MEDIA.get(f['kind'], InputMediaDocument)(media=f['file_id']) for f in chunk]
        messages = await bot.send_media_group(chat_id, media)
        sent += [m.message_id for m in messages]
    return sent


@router.callback_query(F.data.startswith('c:'))
async def card_action(cb: CallbackQuery, bot: Bot, repo: Repo, rules, cfg: Settings, user: dict) -> None:
    uid = user['tg_id']
    _, act, raw = cb.data.split(':')
    iid = int(raw)
    view = repo.get_view(uid)
    if view is None or cb.message is None:
        await cb.answer('Открой карточку командой /inbox', show_alert=True)
        return
    item = repo.get_item(iid) if iid else None

    await drop_aux(bot, repo, uid)

    if act in ('n', 'p'):
        repo.set_pos(uid, max(0, view['pos'] + (1 if act == 'n' else -1)))
    elif act == 'f' and item and item['kind'] == 'album':
        repo.set_aux(uid, await send_album(bot, cb.from_user.id, repo.list_files(iid)))
        await cb.answer()
        return
    elif act == 'f' and item and item['file_id'] and item['kind'] in FILE_KINDS:
        sent = await send_file(bot, cb.from_user.id, item)
        repo.set_aux(uid, sent.message_id)
        await cb.answer()
        return
    elif act == 'e' and item:
        text, kb = edit_prompt(item)
        prompt = await bot.send_message(cb.from_user.id, text, reply_markup=kb)
        repo.set_aux(uid, prompt.message_id)
        repo.set_edit(uid, iid)
        await cb.answer()
        return
    elif act == 'k' and item:
        await cb.message.edit_reply_markup(reply_markup=picker_kb(iid, rules.names))
        await cb.answer()
        return
    elif act == 'd' and item:
        await cb.message.edit_reply_markup(reply_markup=confirm_kb(iid))
        await cb.answer()
        return
    elif act == 'D' and item:
        if item['added_by'] != uid and user['role'] != 'owner':
            await cb.answer('Удалить может автор или владелец', show_alert=True)
            return
        storage.delete(item['storage_path'])
        repo.delete_item(iid)
    elif act == 's' and item:
        repo.update_item(iid, starred=0 if item['starred'] else 1)
    elif act == 'r' and item:
        repo.set_read(iid, uid, not repo.is_read(iid, uid))
    elif act == 'a' and item:
        if item['status'] == 'archived':
            repo.update_item(iid, status='inbox', archived_at=None, archived_by=None)
        else:
            repo.update_item(iid, status='archived', archived_at=now(), archived_by=uid)
    elif act == 'l' and item:
        now_dt = datetime.now(ZoneInfo(cfg.timezone))
        await cb.message.edit_reply_markup(reply_markup=remind_pick_kb(iid, now_dt))
        await cb.answer()
        return

    await cb.answer()
    await refresh_message(cb.message, repo, uid, rules)


@router.callback_query(F.data.startswith('o:'))
async def open_item(cb: CallbackQuery, bot: Bot, repo: Repo, user: dict) -> None:
    uid = user['tg_id']
    iid = int(cb.data.split(':')[1])
    if repo.get_item(iid) is None:
        await cb.answer('Запись не найдена', show_alert=True)
        return
    await cb.answer()
    await open_view(cb.message, bot, repo, uid, 'item', str(iid))


@router.callback_query(F.data.startswith(('rd:', 'rp:')))
async def read_cb(cb: CallbackQuery, bot: Bot, repo: Repo, user: dict) -> None:
    kind, raw_id, raw_page = cb.data.split(':')
    item = repo.get_item(int(raw_id))
    if not item or not item['content']:
        await cb.answer('Текста нет', show_alert=True)
        return
    text, kb = read_page(item, int(raw_page))
    if kind == 'rd':
        await drop_aux(bot, repo, user['tg_id'])
        sent = await cb.message.answer(text, reply_markup=kb)
        repo.set_aux(user['tg_id'], sent.message_id)
    else:
        await cb.message.edit_text(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith('r:'))
async def remind_action(cb: CallbackQuery, bot: Bot, repo: Repo, rules, cfg: Settings, user: dict) -> None:
    _, code, raw = cb.data.split(':')
    uid = user['tg_id']
    iid = int(raw)
    item = repo.get_item(iid)
    if item is None:
        await cb.answer('Запись не найдена', show_alert=True)
        return
    if code == 'custom':
        prompt = await bot.send_message(
            cb.from_user.id,
            'Пришли время: «завтра в 9», «через 2 часа», «12.03 14:00». /cancel — отмена',
        )
        repo.set_aux(uid, prompt.message_id)
        repo.set_remind_input(uid, iid)
        await cb.answer()
        return

    now_dt = datetime.now(ZoneInfo(cfg.timezone))
    if code in ('off', 'done'):
        repo.set_remind(iid, None)
        status = '✓ Готово' if code == 'done' else 'Напоминание снято'
    else:
        if code == 'p10':
            target = now_dt + timedelta(minutes=10)
        elif code == 'p60':
            target = now_dt + timedelta(hours=1)
        elif code == 'p1h':
            target = now_dt + timedelta(hours=1)
        elif code == 'p3d':
            target = now_dt + timedelta(days=3)
        elif code == 'tm9':
            target = (now_dt + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
        elif code == 'mon':
            target = (now_dt + timedelta(days=(7 - now_dt.weekday()) % 7 or 7)).replace(
                hour=9, minute=0, second=0, microsecond=0
            )
        else:
            await cb.answer('Неизвестное действие', show_alert=True)
            return
        repo.set_remind(iid, int(target.timestamp()), 'manual', uid)
        status = f"⏰ {fmt_ts(int(target.timestamp()))}"

    await cb.answer(status[:190])

    is_reminder = bool(cb.message and (cb.message.text or '').startswith('⏰ Напоминание'))
    if is_reminder:
        markup = None if code in ('off', 'done') else reminder_kb(iid)
        await cb.message.edit_text(f"{cb.message.text}\n\n{status}", reply_markup=markup)
    else:
        await refresh_message(cb.message, repo, uid, rules)


@router.callback_query(F.data.startswith('p:'))
async def lock_action(cb: CallbackQuery, bot: Bot, repo: Repo, rules, user: dict) -> None:
    _, act, raw = cb.data.split(':')
    uid = user['tg_id']
    iid = int(raw)
    item = repo.get_item(iid)
    if item is None:
        await cb.answer('Запись не найдена', show_alert=True)
        return
    if act in ('set', 'rm') and item['added_by'] != uid and user['role'] != 'owner':
        await cb.answer('Менять PIN может автор или владелец', show_alert=True)
        return
    if act == 'rm':
        repo.clear_password(iid)
        await cb.answer('PIN снят')
        await refresh_message(cb.message, repo, uid, rules)
        return
    if act == 'l' and item['password_hash']:
        await cb.message.edit_reply_markup(reply_markup=lock_menu_kb(iid))
        await cb.answer()
        return
    mode = 'set' if act in ('l', 'set') else 'unlock'
    prompt = await bot.send_message(
        cb.from_user.id,
        '🔑 Пришли PIN-код из 4 цифр. /cancel — отмена'
        if mode == 'set'
        else '🔓 Введи PIN-код (4 цифры). /cancel — отмена',
    )
    repo.set_aux(uid, prompt.message_id)
    repo.set_lock_input(uid, iid, mode)
    await cb.answer()


@router.callback_query(F.data.startswith('g:'))
async def set_category_cb(cb: CallbackQuery, repo: Repo, rules, user: dict) -> None:
    _, raw_id, raw_idx = cb.data.split(':')
    iid, idx = int(raw_id), int(raw_idx)
    if repo.get_item(iid) is None or idx >= len(rules.names):
        await cb.answer('Запись не найдена', show_alert=True)
        return
    if idx < 0:
        repo.set_category(iid, None, None)
    else:
        repo.set_category(iid, rules.names[idx], 'manual')
    await cb.answer()
    await refresh_message(cb.message, repo, user['tg_id'], rules)


@router.callback_query(F.data == 'noop')
async def noop(cb: CallbackQuery) -> None:
    await cb.answer()
