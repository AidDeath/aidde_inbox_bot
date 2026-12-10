import io
import mimetypes
from collections import Counter
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile
from aiohttp import web

from .. import storage
from ..classify import apply_auto
from ..items import create_text_item, fetch_link, spawn
from ..locks import hash_password, is_valid_pin, verify_password
from ..reminders import presets
from ..repo import Repo, now
from ..ui import SECRET_CATEGORY, trunc
from .keys import BOT, REPO, RULES, TZ, USER

MODES = {'inbox', 'all', 'star', 'archive', 'cat', 'search'}
MAX_PAGE = 50
MAX_FILE = 20 * 1024 * 1024
MAX_NOTE = 4000
FILE_TYPES = {
    'photo': 'image/jpeg',
    'video': 'video/mp4',
    'video_note': 'video/mp4',
    'animation': 'video/mp4',
    'voice': 'audio/ogg',
    'audio': 'audio/mpeg',
}
PATCH_FIELDS = {'starred', 'archived', 'read', 'category', 'note', 'remind_in_days', 'remind_at'}
BULK_MAX = 100
BULK_ACTIONS = {
    'star': {'starred': True},
    'unstar': {'starred': False},
    'read': {'read': True},
    'unread': {'read': False},
    'archive': {'archived': True},
    'unarchive': {'archived': False},
}


class BadInput(ValueError):
    pass


def err(status: int, message: str) -> web.Response:
    return web.json_response({'error': message}, status=status)


def _visibility(repo: Repo, item: dict[str, Any], uid: int) -> tuple[bool, bool]:
    # Разблокировка не сохраняется: содержимое отдаётся только в ответе на верный PIN.
    locked = bool(item['password_hash'])
    return locked, not locked


def brief(repo: Repo, item: dict[str, Any], uid: int) -> dict[str, Any]:
    locked, unlocked = _visibility(repo, item, uid)
    hidden = (locked and not unlocked) or (item['category'] == SECRET_CATEGORY and not locked)
    return {
        'id': item['id'],
        'kind': item['kind'],
        'title': item['title'],
        'url': item['url'],
        'domain': item['domain'],
        'snippet': '' if hidden else trunc(item['description'] or item['note'], 240),
        'created_at': item['created_at'],
        'added_by': repo.user_name(item['added_by']),
        'starred': bool(item['starred']),
        'archived': item['status'] == 'archived',
        'read': repo.is_read(item['id'], uid),
        'category': item['category'],
        'category_source': item['category_src'],
        'has_file': bool(item['file_id']) or item['kind'] == 'album' or bool(item['storage_path']),
        'preview_kind': _preview_kind(repo, item),
        'files_count': len(repo.list_files(item['id'])) if item['kind'] == 'album' else 0,
        'has_text': bool(item['content']),
        'remind_at': item['remind_at'],
        'remind_src': item['remind_src'],
        'locked': locked,
        'unlocked': unlocked,
    }


def _preview_kind(repo: Repo, item: dict[str, Any]) -> str:
    if item['kind'] == 'album':
        files = repo.list_files(item['id'])
        return files[0]['kind'] if files else 'album'
    return item['kind']


def full(repo: Repo, item: dict[str, Any], uid: int, is_owner: bool, reveal: bool = False) -> dict[str, Any]:
    data = brief(repo, item, uid)
    if reveal:
        data['unlocked'] = True
    if data['locked'] and not data['unlocked']:
        data.update({'description': '', 'note': '', 'content': '', 'image_url': None, 'url': None, 'files': []})
        return data
    data.update(
        {
            'files': [
                {'index': i, 'kind': f['kind'], 'file_name': f['file_name']}
                for i, f in enumerate(repo.list_files(item['id']))
            ],
            'description': item['description'],
            'note': item['note'],
            'content': item['content'],
            'image_url': item['image_url'],
            'file_name': item['file_name'],
            'can_delete': is_owner or item['added_by'] == uid,
        }
    )
    return data


def _bool(body: dict, key: str) -> bool:
    if not isinstance(body[key], bool):
        raise BadInput(f'{key}: нужно true или false')
    return body[key]


def _apply_patch(request: web.Request, iid: int, body: dict) -> None:
    repo: Repo = request.app[REPO]
    rules = request.app[RULES]
    uid = request[USER]['tg_id']

    if 'note' in body:
        if not isinstance(body['note'], str) or not body['note'].strip():
            raise BadInput('note: текст не может быть пустым')
        text = body['note'].strip()[:MAX_NOTE]
        repo.update_item(iid, title=trunc(text.splitlines()[0], 120), note=text)
        apply_auto(repo, rules, iid)
    if 'category' in body:
        value = body['category']
        if value is None:
            repo.set_category(iid, None, None)
        elif isinstance(value, str) and value in rules.names:
            repo.set_category(iid, value, 'manual')
        else:
            raise BadInput('category: нет такой категории')
    if 'archived' in body:
        if _bool(body, 'archived'):
            repo.update_item(iid, status='archived', archived_at=now(), archived_by=uid)
        else:
            repo.update_item(iid, status='inbox', archived_at=None, archived_by=None)
    if 'starred' in body:
        repo.update_item(iid, starred=int(_bool(body, 'starred')))
    if 'read' in body:
        repo.set_read(iid, uid, _bool(body, 'read'))
    if 'remind_at' in body:
        value = body['remind_at']
        if value is None:
            repo.set_remind(iid, None)
        elif isinstance(value, str):
            try:
                target = datetime.fromisoformat(value)
            except ValueError as exc:
                raise BadInput('remind_at: нужен ISO-формат времени') from exc
            if target.tzinfo is None:
                raise BadInput('remind_at: нужен часовой пояс')
            if int(target.timestamp()) <= now():
                raise BadInput('remind_at: время уже прошло')
            repo.set_remind(iid, int(target.timestamp()), 'manual', uid)
        else:
            raise BadInput('remind_at: строка ISO или null')
    if 'remind_in_days' in body:
        days = body['remind_in_days']
        if days is None:
            repo.set_remind(iid, None)
        elif isinstance(days, int) and not isinstance(days, bool) and 1 <= days <= 365:
            repo.set_remind(iid, now() + days * 86400)
        else:
            raise BadInput('remind_in_days: число от 1 до 365 или null')


def _item_or_404(request: web.Request) -> dict[str, Any] | None:
    return request.app[REPO].get_item(int(request.match_info['id']))


async def list_items(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    uid = request[USER]['tg_id']
    query = request.query
    mode = query.get('mode', 'inbox')
    arg = query.get('arg', '').strip()
    if mode not in MODES:
        return err(400, 'неизвестный режим')
    try:
        offset = max(0, int(query.get('offset', '0')))
        limit = min(MAX_PAGE, max(1, int(query.get('limit', '20'))))
    except ValueError:
        return err(400, 'offset и limit должны быть числами')

    ids = repo.list_ids(mode, arg, uid)
    items = []
    for iid in ids[offset : offset + limit]:
        item = repo.get_item(iid)
        if item:
            items.append(brief(repo, item, uid))
    return web.json_response({'total': len(ids), 'offset': offset, 'items': items})


async def get_item(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    user = request[USER]
    item = _item_or_404(request)
    if item is None:
        return err(404, 'запись не найдена')
    return web.json_response(full(repo, item, user['tg_id'], user['role'] == 'owner'))


async def patch_item(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    user = request[USER]
    item = _item_or_404(request)
    if item is None:
        return err(404, 'запись не найдена')
    try:
        body = await request.json()
    except ValueError:
        return err(400, 'нужен JSON')
    if not isinstance(body, dict) or not body:
        return err(400, 'нужен JSON-объект с полями для изменения')
    unknown = set(body) - PATCH_FIELDS
    if unknown:
        return err(400, f'неизвестные поля: {", ".join(sorted(unknown))}')
    try:
        _apply_patch(request, item['id'], body)
    except BadInput as exc:
        return err(400, str(exc))
    updated = repo.get_item(item['id'])
    return web.json_response(full(repo, updated, user['tg_id'], user['role'] == 'owner'))


async def delete_item(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    user = request[USER]
    item = _item_or_404(request)
    if item is None:
        return err(404, 'запись не найдена')
    if item['added_by'] != user['tg_id'] and user['role'] != 'owner':
        return err(403, 'удалить может автор или владелец')
    storage.delete(item['storage_path'])
    repo.delete_item(item['id'])
    return web.Response(status=204)


def _file_of(repo: Repo, item: dict[str, Any], index: int) -> dict[str, Any] | None:
    if item['kind'] == 'album':
        files = repo.list_files(item['id'])
        return files[index] if 0 <= index < len(files) else None
    if index == 0 and (item['file_id'] or item['storage_path']):
        return {
            'kind': item['kind'],
            'file_id': item['file_id'],
            'file_name': item['file_name'],
            'storage_path': item['storage_path'],
        }
    return None


async def item_file(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    item = _item_or_404(request)
    if item is None:
        return err(404, 'файла нет')
    try:
        index = int(request.query.get('n', '0'))
    except ValueError:
        return err(400, 'n должно быть числом')
    file = _file_of(repo, item, index)
    if file is None:
        return err(404, 'файла нет')
    name = file['file_name'] or f"{file['kind']}-{item['id']}-{index}"
    ctype = mimetypes.guess_type(name)[0] or FILE_TYPES.get(file['kind'], 'application/octet-stream')
    if file.get('storage_path'):
        return web.Response(
            body=storage.read(file['storage_path']),
            content_type=ctype,
            headers={'Content-Disposition': f"inline; filename*=UTF-8''{quote(name)}"},
        )
    bot = request.app[BOT]
    if bot is None:
        return err(503, 'загрузка файлов недоступна')
    try:
        tg_file = await bot.get_file(file['file_id'])
    except TelegramBadRequest:
        return err(404, 'файл недоступен в Telegram')
    if tg_file.file_size and tg_file.file_size > MAX_FILE:
        return err(413, 'файл больше 20 МБ, лимит Bot API')
    buf = io.BytesIO()
    await bot.download_file(tg_file.file_path, destination=buf)

    return web.Response(
        body=buf.getvalue(),
        content_type=ctype,
        headers={
            'Content-Disposition': f"inline; filename*=UTF-8''{quote(name)}",
            'Cache-Control': 'private, max-age=3600',
        },
    )


async def unlock_item(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    item = _item_or_404(request)
    if item is None:
        return err(404, 'запись не найдена')
    if not item['password_hash']:
        return err(400, 'на записи нет PIN-кода')
    try:
        body = await request.json()
    except ValueError:
        return err(400, 'нужен JSON')
    pin = str((body or {}).get('pin', ''))
    if not verify_password(pin, item['password_hash']):
        return err(403, 'неверный PIN-код')
    updated = repo.get_item(item['id'])
    return web.json_response(
        full(repo, updated, request[USER]['tg_id'], request[USER]['role'] == 'owner', reveal=True)
    )


def _can_manage(user: dict, item: dict) -> bool:
    return user['role'] == 'owner' or item['added_by'] == user['tg_id']


async def set_lock(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    user = request[USER]
    item = _item_or_404(request)
    if item is None:
        return err(404, 'запись не найдена')
    if not _can_manage(user, item):
        return err(403, 'PIN ставит автор или владелец')
    try:
        body = await request.json()
    except ValueError:
        return err(400, 'нужен JSON')
    pin = str((body or {}).get('pin', ''))
    if not is_valid_pin(pin):
        return err(400, 'PIN-код — ровно 4 цифры')
    repo.set_password(item['id'], hash_password(pin))
    updated = repo.get_item(item['id'])
    return web.json_response(full(repo, updated, user['tg_id'], user['role'] == 'owner'))


async def remove_lock(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    user = request[USER]
    item = _item_or_404(request)
    if item is None:
        return err(404, 'запись не найдена')
    if not _can_manage(user, item):
        return err(403, 'PIN снимает автор или владелец')
    repo.clear_password(item['id'])
    updated = repo.get_item(item['id'])
    return web.json_response(full(repo, updated, user['tg_id'], user['role'] == 'owner'))


async def send_file_to_chat(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    bot = request.app[BOT]
    user = request[USER]
    item = _item_or_404(request)
    if item is None:
        return err(404, 'запись не найдена')
    if bot is None:
        return err(503, 'отправка недоступна')
    try:
        index = int(request.query.get('n', '0'))
    except ValueError:
        return err(400, 'n должно быть числом')
    file = _file_of(repo, item, index)
    if file is None:
        return err(404, 'файла нет')
    try:
        if file.get('storage_path'):
            document = FSInputFile(storage.path(file['storage_path']), filename=file['file_name'])
            method = {'photo': 'send_photo', 'video': 'send_video', 'audio': 'send_audio'}.get(
                file['kind'], 'send_document'
            )
            await getattr(bot, method)(user['tg_id'], document)
        else:
            await getattr(bot, f"send_{file['kind']}")(user['tg_id'], file['file_id'])
    except Exception:
        return err(502, 'Telegram не смог отправить файл')
    return web.Response(status=204)


async def meta(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    rules = request.app[RULES]
    user = request[USER]
    now_dt = datetime.now(ZoneInfo(request.app[TZ]))
    counts = {c['name']: c['n'] for c in repo.category_counts()}
    stats = repo.stats(user['tg_id'])
    stats.pop('oldest', None)
    return web.json_response(
        {
            'me': {
                'tg_id': user['tg_id'],
                'name': user['name'],
                'role': user['role'],
            },
            'categories': [
                {'name': c.name, 'n': counts.get(c.name, 0), 'icon': c.icon} for c in rules.categories
            ],
            'stats': stats,
            'remind_presets': [
                {'code': code, 'label': label, 'at': when.isoformat()} for code, label, when in presets(now_dt)
            ],
        }
    )


def _kind_for(content_type: str, name: str) -> str:
    if content_type.startswith('image/'):
        return 'photo'
    if content_type.startswith('video/'):
        return 'video'
    if content_type.startswith('audio/'):
        return 'audio'
    return 'document'


async def upload_item(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    rules = request.app[RULES]
    user = request[USER]
    try:
        form = await request.post()
    except Exception:
        return err(400, 'нужен multipart/form-data')
    upload = form.get('file')
    if not isinstance(upload, web.FileField):
        return err(400, 'в поле file нет файла')
    data = upload.file.read()
    if not data:
        return err(400, 'пустой файл')
    if len(data) > storage.MAX_UPLOAD:
        return err(413, 'файл больше 20 МБ')
    name = storage.safe_name(upload.filename or 'file')
    rel = storage.save(data, name)
    caption = str(form.get('text') or '')
    kind = _kind_for(upload.content_type or '', name)
    title = trunc(caption.splitlines()[0], 120) if caption.strip() else name
    iid = repo.add_item(
        kind=kind,
        title=title,
        note=caption,
        file_name=name,
        storage_path=rel,
        added_by=user['tg_id'],
    )
    apply_auto(repo, rules, iid)
    item = repo.get_item(iid)
    return web.json_response(full(repo, item, user['tg_id'], user['role'] == 'owner'), status=201)


async def create_item(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    rules = request.app[RULES]
    user = request[USER]
    try:
        body = await request.json()
    except ValueError:
        return err(400, 'нужен JSON')
    text = body.get('text') if isinstance(body, dict) else None
    if not isinstance(text, str) or not text.strip():
        return err(400, 'текст пустой')
    item, created = create_text_item(repo, rules, user['tg_id'], text.strip()[:MAX_NOTE])
    data = full(repo, item, user['tg_id'], user['role'] == 'owner')
    if not created:
        return web.json_response({'duplicate': True, 'item': data}, status=409)
    if item['kind'] == 'link':
        spawn(fetch_link(repo, rules, item['id']))
    return web.json_response(data, status=201)


async def bulk_items(request: web.Request) -> web.Response:
    user = request[USER]
    try:
        body = await request.json()
    except ValueError:
        return err(400, 'нужен JSON')
    if not isinstance(body, dict):
        return err(400, 'нужен JSON-объект')
    ids = body.get('ids')
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= BULK_MAX
        or not all(isinstance(i, int) and not isinstance(i, bool) for i in ids)
    ):
        return err(400, f'ids: от 1 до {BULK_MAX} номеров записей')
    action = body.get('action')
    if action == 'category':
        patch = {'category': body.get('category')}
    elif action in BULK_ACTIONS:
        patch = BULK_ACTIONS[action]
    else:
        return err(400, 'неизвестное действие')
    repo: Repo = request.app[REPO]
    updated = 0
    try:
        for iid in ids:
            if repo.get_item(iid) is None:
                continue
            _apply_patch(request, iid, patch)
            updated += 1
    except BadInput as exc:
        return err(400, str(exc))
    return web.json_response({'updated': updated, 'by': user['tg_id']})


async def stats(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    rules = request.app[RULES]
    user = request[USER]
    tz = ZoneInfo(request.app[TZ])
    data = repo.stats(user['tg_id'])
    data['oldest'] = brief(repo, data['oldest'], user['tg_id']) if data['oldest'] else None

    per_day = Counter(datetime.fromtimestamp(ts, tz).date().isoformat() for ts in repo.created_since(now() - 30 * 86400))
    today = datetime.now(tz).date()
    data['daily'] = [
        {'day': d.isoformat(), 'n': per_day.get(d.isoformat(), 0)}
        for d in (today - timedelta(days=back) for back in range(29, -1, -1))
    ]
    counts = {c['name']: c['n'] for c in repo.category_counts()}
    data['categories'] = [
        {'name': c.name, 'n': counts.get(c.name, 0), 'icon': c.icon} for c in rules.categories
    ]
    data['reads_week'] = repo.reads_since(now() - 7 * 86400)
    return web.json_response(data)


def register(app: web.Application) -> None:
    app.router.add_get('/api/meta', meta)
    app.router.add_get('/api/stats', stats)
    app.router.add_post('/api/items', create_item)
    app.router.add_post('/api/upload', upload_item)
    app.router.add_post('/api/items/bulk', bulk_items)
    app.router.add_get('/api/items', list_items)
    app.router.add_get(r'/api/items/{id:\d+}', get_item)
    app.router.add_patch(r'/api/items/{id:\d+}', patch_item)
    app.router.add_delete(r'/api/items/{id:\d+}', delete_item)
    app.router.add_get(r'/api/items/{id:\d+}/file', item_file)
    app.router.add_post(r'/api/items/{id:\d+}/send', send_file_to_chat)
    app.router.add_post(r'/api/items/{id:\d+}/unlock', unlock_item)
    app.router.add_post(r'/api/items/{id:\d+}/lock', set_lock)
    app.router.add_delete(r'/api/items/{id:\d+}/lock', remove_lock)
