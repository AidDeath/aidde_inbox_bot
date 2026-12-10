import html
import re
import time
from datetime import datetime, timedelta
from datetime import datetime
from typing import Any

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CopyTextButton
from aiogram.types import InlineKeyboardButton as Btn
from aiogram.types import InlineKeyboardMarkup

from .fetch import reading_minutes
from .reminders import presets
from .repo import Repo

KIND_ICON = {
    'link': '🔗',
    'note': '📝',
    'photo': '🖼',
    'document': '📎',
    'video': '🎬',
    'voice': '🎙',
    'audio': '🎵',
    'video_note': '⭕',
    'animation': '🎞',
    'album': '🖼',
}
SECRET_CATEGORY = 'Секреты'
SOURCE_LABEL = {'rule': ' (авто)', 'model': ' (авто)', 'hashtag': ' (хэштег)'}
MODE_LABEL = {'inbox': '📥 Входящие', 'all': '📚 Все', 'star': '⭐ Избранное', 'archive': '🗄 Архив'}
UNITS = {'h': 3600, 'ч': 3600, 'd': 86400, 'д': 86400, 'w': 604800, 'н': 604800}
PAGE_LIMIT = 3300
PIECE = 600


def esc(value: Any) -> str:
    return html.escape(str(value or ''), quote=False)


def trunc(value: str, limit: int) -> str:
    value = (value or '').strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + '…'


def ago(ts: int) -> str:
    d = int(time.time()) - ts
    if d < 60:
        return 'только что'
    if d < 3600:
        return f'{d // 60} мин назад'
    if d < 86400:
        return f'{d // 3600} ч назад'
    return f'{d // 86400} дн. назад'


def fmt_ts(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime('%d.%m %H:%M')


def parse_duration(text: str) -> int | None:
    m = re.fullmatch(r'\s*(\d{1,4})\s*([a-zа-я]+)\s*', text or '', re.IGNORECASE)
    if not m:
        return None
    unit = UNITS.get(m.group(2).lower())
    return int(m.group(1)) * unit if unit else None


def mode_label(mode: str, arg: str) -> str:
    if mode == 'search':
        return f'🔎 «{esc(trunc(arg, 40))}»'
    if mode == 'cat':
        return f'📂 {esc(arg)}'
    if mode == 'item':
        return '📌 Запись'
    return MODE_LABEL.get(mode, mode)


def paginate(text: str, limit: int = PAGE_LIMIT) -> list[str]:
    pieces = []
    for line in text.split('\n'):
        for start in range(0, max(len(line), 1), PIECE):
            pieces.append(line[start : start + PIECE])
    pages, current, size = [], [], 0
    for piece in pieces:
        cost = len(esc(piece)) + 1
        if current and size + cost > limit:
            pages.append('\n'.join(current))
            current, size = [], 0
        current.append(piece)
        size += cost
    pages.append('\n'.join(current))
    return pages


def card_text(
    item: dict, read: bool, adder: str, head: str, files: int = 0, icon: str = '', hidden: bool | None = None
) -> str:
    if hidden is None:
        hidden = item['category'] == SECRET_CATEGORY
    title = item['title'] or '(без названия)'
    lines = [head, '', f"{KIND_ICON.get(item['kind'], '•')} <b>{esc(trunc(title, 200))}</b>"]

    meta = []
    if item['domain']:
        meta.append(esc(item['domain']))
    if item['content']:
        meta.append(f"⏱ {reading_minutes(item['content'])} мин")
    if item['kind'] == 'album':
        meta.append(f'{files} шт.')
    meta.append(f'👤 {esc(adder)}')
    meta.append(ago(item['created_at']))
    lines.append(' · '.join(meta))

    if hidden:
        if item.get('password_hash'):
            lines += ['', '🔐 Защищено PIN-кодом']
        else:
            lines += ['', '🔒 Содержимое скрыто, открой заметку']
    else:
        if item['description']:
            lines += ['', f"<i>{esc(trunc(item['description'], 400))}</i>"]
        note = (item['note'] or '').strip()
        first_line = note.splitlines()[0].strip() if note else ''
        link_first = first_line.startswith(('http://', 'https://'))
        if item['kind'] == 'link' and item['url'] and not link_first:
            # Ссылка внутри текста: в тексте она лишняя, открывается кнопкой.
            note = ' '.join(re.sub(r'https?://\S+', ' ', note).split())
        if note and note != (item['url'] or ''):
            if item['kind'] == 'note':
                lines += ['', esc(trunc(note, 800))]
            else:
                lines += ['', '💬 ' + esc(trunc(note, 300))]

    footer = []
    if item['category']:
        label = f"{icon} {item['category']}".strip()
        footer.append(f"{esc(label)}{SOURCE_LABEL.get(item['category_src'], '')}")
    if item['starred']:
        footer.append('⭐')
    if read:
        footer.append('👁 прочитано')
    if item['status'] == 'archived':
        footer.append('🗄 в архиве')
    if item['remind_at']:
        src = ' (из текста)' if item['remind_src'] == 'text' else ''
        footer.append(f"⏰ {fmt_ts(item['remind_at'])}{src}")
    if footer:
        lines += ['', ' · '.join(footer)]
    return '\n'.join(lines)


def card_kb(item: dict, read: bool, unlocked: bool = True) -> InlineKeyboardMarkup:
    iid = item['id']
    rows = []
    top = []
    locked = bool(item.get('password_hash')) and not unlocked
    if locked:
        rows.append([Btn(text='🔓 Ввести PIN', callback_data=f'p:u:{iid}')])
    if not locked and item['kind'] == 'link' and item['url']:
        top.append(Btn(text='🔗 Открыть', url=item['url']))
    if not locked and item['content']:
        top.append(Btn(text='📖 Читать', callback_data=f'rd:{iid}:0'))
    if locked:
        pass
    elif item['file_id'] or item['kind'] == 'album':
        top.append(Btn(text='📎 Файл', callback_data=f'c:f:{iid}'))
    if not locked and item['content']:
        pass
    if top:
        rows.append(top)
    rows.append(
        [
            Btn(text='★' if item['starred'] else '☆', callback_data=f'c:s:{iid}'),
            Btn(text='↺' if read else '✓', callback_data=f'c:r:{iid}'),
            Btn(text='⏰✕' if item['remind_at'] else '⏰', callback_data=f'c:l:{iid}'),
            Btn(text='🗄↩' if item['status'] == 'archived' else '🗄', callback_data=f'c:a:{iid}'),
        ]
    )
    row = [
        Btn(text='◀', callback_data='c:p:0'),
        Btn(text='📂', callback_data=f'c:k:{iid}'),
        Btn(text='🔑', callback_data=f'p:l:{iid}'),
    ]
    if not locked:
        row.append(Btn(text='✏️', callback_data=f'c:e:{iid}'))
    row += [Btn(text='🗑', callback_data=f'c:d:{iid}'), Btn(text='▶', callback_data='c:n:0')]
    rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def picker_kb(iid: int, names: list[str]) -> InlineKeyboardMarkup:
    rows = []
    for start in range(0, len(names), 2):
        rows.append(
            [
                Btn(text=name, callback_data=f'g:{iid}:{idx}')
                for idx, name in enumerate(names[start : start + 2], start=start)
            ]
        )
    rows.append([Btn(text='Сбросить', callback_data=f'g:{iid}:-1'), Btn(text='« Назад', callback_data=f'c:x:{iid}')])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def remind_pick_kb(iid: int, now: datetime) -> InlineKeyboardMarkup:
    buttons = [Btn(text=label, callback_data=f'r:{code}:{iid}') for code, label, _ in presets(now)]
    rows = [buttons[0:2], buttons[2:4]]
    rows.append([Btn(text='🕓 Своё время', callback_data=f'r:custom:{iid}')])
    rows.append([Btn(text='✕ Снять', callback_data=f'r:off:{iid}'), Btn(text='« Назад', callback_data=f'c:x:{iid}')])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reminder_text(item: dict, adder: str) -> str:
    meta = ' · '.join(x for x in (item['domain'], f'добавил {esc(adder)}') if x)
    return f"⏰ <b>Напоминание</b>\n\n<b>{esc(trunc(item['title'], 150))}</b>\n{meta}"


def reminder_kb(iid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [Btn(text='Открыть', callback_data=f'o:{iid}')],
            [
                Btn(text='+10 мин', callback_data=f'r:p10:{iid}'),
                Btn(text='+1 ч', callback_data=f'r:p60:{iid}'),
                Btn(text='Завтра', callback_data=f'r:tm9:{iid}'),
            ],
            [Btn(text='✓ Готово', callback_data=f'r:done:{iid}')],
        ]
    )


def lock_menu_kb(iid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [Btn(text='Сменить PIN', callback_data=f'p:set:{iid}'), Btn(text='Снять PIN', callback_data=f'p:rm:{iid}')],
            [Btn(text='« Назад', callback_data=f'c:x:{iid}')],
        ]
    )


def confirm_kb(iid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [Btn(text='🗑 Удалить навсегда', callback_data=f'c:D:{iid}'), Btn(text='Отмена', callback_data=f'c:x:{iid}')]
        ]
    )


COPY_BUTTON_LIMIT = 256
PROMPT_LIMIT = 3300


def edit_prompt(item: dict) -> tuple[str, InlineKeyboardMarkup]:
    source = (item['note'] or item['title'] or '').strip()
    shown = source
    while len(esc(shown)) > PROMPT_LIMIT and shown:
        shown = shown[: len(shown) * 3 // 4]
    cut = ' …' if shown != source else ''
    text = (
        f'✏️ Редактирование #{item["id"]}\n'
        'Пришли новый текст — он станет заголовком и содержимым.\n'
        'Текст ниже можно скопировать нажатием на него.\n\n'
        f'<code>{esc(shown)}</code>{cut}\n\n/cancel — отмена'
    )
    rows = []
    if source and len(source) <= COPY_BUTTON_LIMIT:
        rows.append([Btn(text='📋 Скопировать текст', copy_text=CopyTextButton(text=source))])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def card(repo: Repo, uid: int, view: dict, rules=None) -> tuple[str, InlineKeyboardMarkup | None, int | None]:
    ids = repo.list_ids(view['mode'], view['arg'], uid)
    head = mode_label(view['mode'], view['arg'])
    if not ids:
        return f'{head}\n\n📭 Здесь пусто', None, None
    pos = min(max(view['pos'], 0), len(ids) - 1)
    if pos != view['pos']:
        repo.set_pos(uid, pos)
    item = repo.get_item(ids[pos])
    read = repo.is_read(item['id'], uid)
    # PIN не запоминается: закрытая запись всегда показывается скрытой.
    unlocked = not item['password_hash']
    hidden = (not unlocked) or (item['category'] == SECRET_CATEGORY and not item['password_hash'])
    text = card_text(
        item,
        read,
        repo.user_name(item['added_by']),
        f'{head} · <b>{pos + 1}/{len(ids)}</b>',
        len(repo.list_files(item['id'])) if item['kind'] == 'album' else 0,
        rules.icon(item['category']) if rules and item['category'] else '',
        hidden,
    )
    return text, card_kb(item, read, unlocked), item['id']


def current_item_id(repo: Repo, uid: int) -> int | None:
    view = repo.get_view(uid)
    if not view:
        return None
    ids = repo.list_ids(view['mode'], view['arg'], uid)
    if not ids:
        return None
    return ids[min(max(view['pos'], 0), len(ids) - 1)]


def read_page(item: dict, page: int) -> tuple[str, InlineKeyboardMarkup]:
    pages = paginate(item['content'])
    page = min(max(page, 0), len(pages) - 1)
    text = f"<i>{esc(trunc(item['title'], 120))}</i> · {page + 1}/{len(pages)}\n\n" + esc(pages[page])
    nav = []
    if page > 0:
        nav.append(Btn(text='◀', callback_data=f"rp:{item['id']}:{page - 1}"))
    nav.append(Btn(text=f'{page + 1}/{len(pages)}', callback_data='noop'))
    if page < len(pages) - 1:
        nav.append(Btn(text='▶', callback_data=f"rp:{item['id']}:{page + 1}"))
    rows = [nav]
    if item['url']:
        rows.append([Btn(text='🔗 Оригинал', url=item['url'])])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _edit(method, **kwargs) -> None:
    try:
        await method(**kwargs)
    except TelegramBadRequest as exc:
        if 'not modified' not in str(exc):
            raise


async def refresh_message(message, repo: Repo, uid: int, rules=None) -> None:
    text, kb, _ = card(repo, uid, repo.get_view(uid), rules)
    await _edit(message.edit_text, text=text, reply_markup=kb)


async def refresh_stored(bot, repo: Repo, uid: int, rules=None) -> None:
    view = repo.get_view(uid)
    if not view or not view['card_msg_id']:
        return
    text, kb, _ = card(repo, uid, view, rules)
    await _edit(
        bot.edit_message_text,
        text=text,
        chat_id=view['chat_id'],
        message_id=view['card_msg_id'],
        reply_markup=kb,
    )
