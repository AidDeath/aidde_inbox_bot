import asyncio
import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, ReactionTypeEmoji

from ..classify import apply_auto, hashtag_category
from ..locks import hash_password, is_valid_pin, verify_password
from ..config import Settings
from ..items import create_text_item, fetch_link, spawn
from ..ocr import ocr_item
from ..reminders import parse_reminder
from ..transcribe import MAX_SECONDS, transcribe_item
from ..repo import Repo
from ..ui import ago, esc, fmt_ts, read_page, refresh_stored, trunc
from .browse import drop_aux, send_album

log = logging.getLogger(__name__)
router = Router(name='capture')

HASHTAG_ONLY_RE = re.compile(r'^\s*(?:[-−]?#[\w\-]{2,40}\s*)+$')
MEDIA = F.photo | F.document | F.video | F.voice | F.audio | F.video_note | F.animation
ALBUM_WAIT = 1.5
albums: dict[str, list[Message]] = {}
album_timers: dict[str, asyncio.Task] = {}

# Телеграм при пересылке с комментарием отправляет комментарий ПЕРВЫМ, а пересланные
# сообщения следом. Поэтому хэштег не применяется к текущей карточке сразу: он ждёт
# новые пересланные записи, а если их нет — через пару секунд относится к карточке.
PENDING_TTL = 20
PENDING_DELAY = 2.5
pending: dict[int, dict] = {}


def set_pending(uid: int, category: str) -> None:
    pending[uid] = {
        'category': category,
        'until': time.monotonic() + PENDING_TTL,
        'used': False,
        'applied_to': None,
    }


def claim_pending(uid: int) -> tuple[str | None, int | None]:
    """Забирает категорию для новой записи. Возвращает её и запись, куда она была применена раньше."""
    entry = pending.get(uid)
    if not entry or entry['until'] < time.monotonic():
        pending.pop(uid, None)
        return None, None
    previous = entry.get('applied_to')
    entry['applied_to'] = None
    entry['used'] = True
    return entry['category'], previous


def pending_unused(uid: int) -> dict | None:
    entry = pending.get(uid)
    if not entry or entry['used'] or entry['until'] < time.monotonic():
        return None
    return entry


def apply_pending_category(repo: Repo, uid: int, iid: int) -> None:
    """Ставит категорию новой записи и снимает её с предыдущей, если таймер успел её туда поставить."""
    category, previous = claim_pending(uid)
    if not category:
        return
    if previous and previous != iid:
        old = repo.get_item(previous)
        if old and old['category'] == category and old['category_src'] == 'hashtag':
            repo.set_category(previous, None, None)
    repo.set_category(iid, category, 'hashtag')


def is_forward(message: Message) -> bool:
    return bool(
        getattr(message, 'forward_origin', None)
        or getattr(message, 'forward_from', None)
        or getattr(message, 'forward_from_chat', None)
        or getattr(message, 'forward_sender_name', None)
    )


async def apply_pending_later(bot: Bot, repo: Repo, rules, uid: int, category: str) -> None:
    await asyncio.sleep(PENDING_DELAY)
    entry = pending_unused(uid)
    if entry is None:
        return
    view = repo.get_view(uid)
    if not view:
        return
    ids = repo.list_ids(view['mode'], view['arg'], uid)
    if not ids:
        return
    iid = ids[min(max(view['pos'], 0), len(ids) - 1)]
    entry['used'] = True
    entry['applied_to'] = iid
    repo.set_category(iid, category, 'hashtag')
    await refresh_stored(bot, repo, uid, rules)


async def apply_hashtags_to_current(bot: Bot, repo: Repo, rules, uid: int, text: str) -> list[str]:
    """Хэштеги-команды на текущей карточке. Возвращает хэштеги, которых нет среди категорий."""
    view = repo.get_view(uid)
    if not view:
        return []
    ids = repo.list_ids(view['mode'], view['arg'], uid)
    if not ids:
        return []
    iid = ids[min(max(view['pos'], 0), len(ids) - 1)]
    unknown = []
    for token in text.split():
        negative = token[0] in '-−'
        name = token.lstrip('-−#')
        category = hashtag_category(rules, name)
        if category is None:
            unknown.append(name)
            continue
        item = repo.get_item(iid)
        if negative:
            if item['category'] == category:
                repo.set_category(iid, None, None)
        else:
            repo.set_category(iid, category, 'hashtag')
    await refresh_stored(bot, repo, uid, rules)
    return unknown


def auto_remind(repo: Repo, cfg: Settings, iid: int, text: str, uid: int) -> None:
    item = repo.get_item(iid)
    if item is None or item['remind_at']:
        return
    target = parse_reminder(text, datetime.now(ZoneInfo(cfg.timezone)))
    if target:
        repo.set_remind(iid, int(target.timestamp()), 'text', uid)


async def apply_lock_input(
    message: Message, bot: Bot, repo: Repo, rules, uid: int, iid: int, mode: str, text: str
) -> None:
    item = repo.get_item(iid)
    await drop_aux(bot, repo, uid)
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    if item is None:
        await message.answer('Запись уже удалена.')
        return
    pin = text.strip()
    if mode == 'set':
        if not is_valid_pin(pin):
            await message.answer(f'PIN-код — ровно 4 цифры. Пришли ещё раз или /cancel.')
            return
        repo.set_password(iid, hash_password(pin))
    else:
        if not verify_password(pin, item['password_hash']):
            await message.answer('Неверный PIN-код.')
            return
        await reveal_once(message, bot, repo, item)
        await refresh_stored(bot, repo, uid, rules)
        return
    await refresh_stored(bot, repo, uid, rules)


async def reveal_once(message: Message, bot: Bot, repo: Repo, item: dict) -> None:
    """Показывает содержимое один раз. Ничего не запоминает: следующий показ снова спросит PIN."""
    if item['kind'] == 'album' and repo.list_files(item['id']):
        await send_album(bot, message.chat.id, repo.list_files(item['id']))
    elif item['content']:
        text, kb = read_page(item, 0)
        await message.answer(text, reply_markup=kb)
    elif item['file_id']:
        await getattr(bot, f"send_{item['kind']}")(message.chat.id, item['file_id'])
    else:
        body = (item['note'] or item['description'] or '').strip()
        await message.answer(esc(trunc(body, 3500)) or 'Содержимого нет.')


async def apply_remind_input(
    message: Message, bot: Bot, repo: Repo, rules, cfg: Settings, uid: int, iid: int, text: str
) -> None:
    await drop_aux(bot, repo, uid)
    target = parse_reminder(text, datetime.now(ZoneInfo(cfg.timezone)))
    if target is None:
        await message.answer('Не понял время. Примеры: «завтра в 9», «через 2 часа», «12.03 14:00».')
        return
    repo.set_remind(iid, int(target.timestamp()), 'manual', uid)
    await message.answer(f'⏰ Напомню: {fmt_ts(int(target.timestamp()))}')
    await refresh_stored(bot, repo, uid, rules)


async def apply_edit(
    message: Message, bot: Bot, repo: Repo, rules, cfg: Settings, uid: int, iid: int, text: str
) -> None:
    if repo.get_item(iid) is None:
        await drop_aux(bot, repo, uid)
        await message.answer('Запись уже удалена.')
        return
    repo.update_item(iid, title=trunc(text.strip().splitlines()[0], 120), note=text)
    apply_auto(repo, rules, iid)
    auto_remind(repo, cfg, iid, text, uid)
    await drop_aux(bot, repo, uid)
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    await refresh_stored(bot, repo, uid, rules)


async def save_text(message: Message, repo: Repo, rules, cfg: Settings, uid: int) -> None:
    text = message.text or ''
    item, created = create_text_item(repo, rules, uid, text)
    if not created:
        await message.reply(
            f"↩️ Уже есть: <b>{esc(trunc(item['title'], 80))}</b> · #{item['id']}, "
            f"добавил {esc(repo.user_name(item['added_by']))}, {ago(item['created_at'])}"
        )
        return
    auto_remind(repo, cfg, item['id'], text, uid)
    apply_pending_category(repo, uid, item['id'])
    if item['kind'] == 'link':
        reply = await message.reply(f"✅ Сохранил #{item['id']}")
        spawn(_enrich_and_report(repo, rules, item['id'], reply))
    else:
        await message.reply(f"📝 Заметка #{item['id']}")


async def _enrich_and_report(repo: Repo, rules, iid: int, reply: Message) -> None:
    title = await fetch_link(repo, rules, iid)
    if title:
        try:
            await reply.edit_text(f'✅ {esc(trunc(title, 150))}\n#{iid}')
        except Exception:
            pass


@router.message(F.text)
async def on_text(message: Message, bot: Bot, repo: Repo, rules, cfg: Settings, user: dict) -> None:
    text = message.text
    if text.startswith('/'):
        return
    uid = user['tg_id']
    view = repo.get_view(uid)
    if view and view['lock_item']:
        await apply_lock_input(message, bot, repo, rules, uid, view['lock_item'], view['lock_mode'] or 'set', text)
        return
    if view and view['remind_item']:
        await apply_remind_input(message, bot, repo, rules, cfg, uid, view['remind_item'], text)
        return
    if view and view['edit_item']:
        await apply_edit(message, bot, repo, rules, cfg, uid, view['edit_item'], text)
        return
    if HASHTAG_ONLY_RE.match(text):
        tokens = text.split()
        if any(token[0] in '-−' for token in tokens):
            unknown = await apply_hashtags_to_current(bot, repo, rules, uid, text)
            if unknown:
                names = ', '.join('#' + n for n in unknown)
                await message.reply(f'Нет такой категории: {names}. Список: /cats')
            return
        category = None
        unknown = []
        for token in tokens:
            name = token.lstrip('-−#')
            found = hashtag_category(rules, name)
            if found is None:
                unknown.append(name)
            else:
                category = found
        if unknown:
            names = ', '.join('#' + n for n in unknown)
            await message.reply(f'Нет такой категории: {names}. Список: /cats')
            return
        if category:
            set_pending(uid, category)
            spawn(apply_pending_later(bot, repo, rules, uid, category))
            try:
                await bot.set_message_reaction(
                    message.chat.id, message.message_id, reaction=[ReactionTypeEmoji(emoji='👌')]
                )
            except Exception:
                pass
        return
    await save_text(message, repo, rules, cfg, uid)


def media_info(m: Message) -> tuple[str, str, str | None, str]:
    if m.photo:
        return 'photo', m.photo[-1].file_id, None, 'Фото'
    if m.animation:
        return 'animation', m.animation.file_id, m.animation.file_name, 'Анимация'
    if m.document:
        return 'document', m.document.file_id, m.document.file_name, 'Файл'
    if m.video:
        return 'video', m.video.file_id, m.video.file_name, 'Видео'
    if m.video_note:
        return 'video_note', m.video_note.file_id, None, 'Кружок'
    if m.voice:
        return 'voice', m.voice.file_id, None, f'Голосовое {m.voice.duration} с'
    return 'audio', m.audio.file_id, m.audio.file_name, (m.audio.title or 'Аудио')


async def flush_album(group_id: str, bot: Bot, repo: Repo, rules, uid: int) -> None:
    await asyncio.sleep(ALBUM_WAIT)
    parts = sorted(albums.pop(group_id, []), key=lambda m: m.message_id)
    album_timers.pop(group_id, None)
    if not parts:
        return
    caption = next((p.caption for p in parts if p.caption), '') or ''
    files = [{'kind': k, 'file_id': f, 'file_name': n} for k, f, n, _ in map(media_info, parts)]
    title = trunc(caption.splitlines()[0], 120) if caption.strip() else f'Альбом из {len(files)}'
    iid = repo.add_item(kind='album', title=title, note=caption, added_by=uid)
    repo.add_files(iid, files)
    apply_auto(repo, rules, iid)
    apply_pending_category(repo, uid, iid)
    await parts[0].reply(f'✅ Сохранил альбом #{iid} ({len(files)} шт.)')
    spawn(ocr_item(bot, repo, iid))


def queue_album(message: Message, bot: Bot, repo: Repo, rules, uid: int) -> None:
    group_id = message.media_group_id
    albums.setdefault(group_id, []).append(message)
    previous = album_timers.get(group_id)
    if previous:
        previous.cancel()
    album_timers[group_id] = asyncio.create_task(flush_album(group_id, bot, repo, rules, uid))


@router.message(MEDIA)
async def on_media(message: Message, bot: Bot, repo: Repo, rules, cfg: Settings, user: dict) -> None:
    if message.media_group_id:
        queue_album(message, bot, repo, rules, user['tg_id'])
        return
    kind, file_id, name, label = media_info(message)
    caption = message.caption or ''
    title = trunc(caption.splitlines()[0], 120) if caption.strip() else (name or label)
    iid = repo.add_item(
        kind=kind,
        title=title,
        note=caption,
        file_id=file_id,
        file_name=name,
        added_by=user['tg_id'],
    )
    apply_auto(repo, rules, iid)
    apply_pending_category(repo, user['tg_id'], iid)
    if caption:
        auto_remind(repo, cfg, iid, caption, user['tg_id'])
    await message.reply(f'✅ Сохранил #{iid}')
    if kind == 'photo':
        spawn(ocr_item(bot, repo, iid))
    elif kind == 'voice' and message.voice.duration <= MAX_SECONDS:
        spawn(transcribe_item(bot, repo, iid))
