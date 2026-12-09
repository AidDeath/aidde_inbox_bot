import asyncio
import logging
import re

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import Message, ReactionTypeEmoji

from ..classify import apply_auto, hashtag_category
from ..fetch import domain_of, extract_urls, fetch_preview, normalize_url, url_hash
from ..repo import Repo
from ..ui import ago, esc, refresh_stored, trunc
from .browse import drop_aux

log = logging.getLogger(__name__)
router = Router(name='capture')

HASHTAG_ONLY_RE = re.compile(r'^\s*(?:[-−]?#[\w\-]{2,40}\s*)+$')
MEDIA = F.photo | F.document | F.video | F.voice | F.audio | F.video_note | F.animation
background: set[asyncio.Task] = set()
ALBUM_WAIT = 1.5
albums: dict[str, list[Message]] = {}
album_timers: dict[str, asyncio.Task] = {}


def spawn(coro) -> None:
    task = asyncio.create_task(coro)
    background.add(task)
    task.add_done_callback(background.discard)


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
    await refresh_stored(bot, repo, uid)
    return unknown


async def apply_edit(message: Message, bot: Bot, repo: Repo, rules, uid: int, iid: int, text: str) -> None:
    if repo.get_item(iid) is None:
        await drop_aux(bot, repo, uid)
        await message.answer('Запись уже удалена.')
        return
    repo.update_item(iid, title=trunc(text.strip().splitlines()[0], 120), note=text)
    apply_auto(repo, rules, iid)
    await drop_aux(bot, repo, uid)
    try:
        await message.delete()
    except TelegramBadRequest:
        pass
    await refresh_stored(bot, repo, uid)


async def enrich_link(repo: Repo, rules, iid: int, reply: Message) -> None:
    item = repo.get_item(iid)
    try:
        preview = await fetch_preview(item['url'])
    except Exception:
        log.info('preview failed for %s', item['url'], exc_info=True)
        preview = None
    if preview is not None:
        title = preview.title or item['title']
        repo.update_item(
            iid,
            title=title,
            description=trunc(preview.description, 1000),
            content=preview.content,
            image_url=preview.image_url,
            domain=preview.domain or item['domain'],
        )
        try:
            await reply.edit_text(f'✅ {esc(trunc(title, 150))}\n#{iid}')
        except Exception:
            pass
    apply_auto(repo, rules, iid)


async def save_text(message: Message, repo: Repo, rules, uid: int) -> None:
    text = message.text or ''
    urls = extract_urls(text)
    for entity in message.entities or []:
        if entity.type == 'text_link' and entity.url:
            urls.append(entity.url)

    if urls:
        url = normalize_url(urls[0])
        existing = repo.get_item_by_hash(url_hash(url))
        if existing:
            await message.reply(
                f"↩️ Уже есть: <b>{esc(trunc(existing['title'], 80))}</b> · #{existing['id']}, "
                f"добавил {esc(repo.user_name(existing['added_by']))}, {ago(existing['created_at'])}"
            )
            return
        iid = repo.add_item(
            kind='link',
            url=url,
            url_hash=url_hash(url),
            domain=domain_of(url),
            title=url,
            note=text,
            added_by=uid,
        )
        reply = await message.reply(f'✅ Сохранил #{iid}')
        spawn(enrich_link(repo, rules, iid, reply))
    else:
        first = text.strip().splitlines()[0]
        iid = repo.add_item(kind='note', title=trunc(first, 120), note=text, added_by=uid)
        apply_auto(repo, rules, iid)
        await message.reply(f'📝 Заметка #{iid}')


@router.message(F.text)
async def on_text(message: Message, bot: Bot, repo: Repo, rules, user: dict) -> None:
    text = message.text
    if text.startswith('/'):
        return
    uid = user['tg_id']
    view = repo.get_view(uid)
    if view and view['edit_item']:
        await apply_edit(message, bot, repo, rules, uid, view['edit_item'], text)
        return
    if HASHTAG_ONLY_RE.match(text):
        unknown = await apply_hashtags_to_current(bot, repo, rules, uid, text)
        if unknown:
            names = ', '.join('#' + n for n in unknown)
            await message.reply(f'Нет такой категории: {names}. Список: /cats')
        else:
            try:
                await bot.set_message_reaction(
                    message.chat.id, message.message_id, reaction=[ReactionTypeEmoji(emoji='👌')]
                )
            except Exception:
                pass
        return
    await save_text(message, repo, rules, uid)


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


async def flush_album(group_id: str, repo: Repo, rules, uid: int) -> None:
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
    await parts[0].reply(f'✅ Сохранил альбом #{iid} ({len(files)} шт.)')


def queue_album(message: Message, repo: Repo, rules, uid: int) -> None:
    group_id = message.media_group_id
    albums.setdefault(group_id, []).append(message)
    previous = album_timers.get(group_id)
    if previous:
        previous.cancel()
    album_timers[group_id] = asyncio.create_task(flush_album(group_id, repo, rules, uid))


@router.message(MEDIA)
async def on_media(message: Message, repo: Repo, rules, user: dict) -> None:
    if message.media_group_id:
        queue_album(message, repo, rules, user['tg_id'])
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
    await message.reply(f'✅ Сохранил #{iid}')
