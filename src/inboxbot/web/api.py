import io
import mimetypes
from typing import Any
from urllib.parse import quote

from aiogram.exceptions import TelegramBadRequest
from aiohttp import web

from ..classify import apply_auto
from ..repo import Repo, now
from ..ui import trunc
from .keys import BOT, REPO, RULES, USER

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
PATCH_FIELDS = {'starred', 'archived', 'read', 'category', 'note', 'remind_in_days'}


class BadInput(ValueError):
    pass


def err(status: int, message: str) -> web.Response:
    return web.json_response({'error': message}, status=status)


def brief(repo: Repo, item: dict[str, Any], uid: int) -> dict[str, Any]:
    return {
        'id': item['id'],
        'kind': item['kind'],
        'title': item['title'],
        'url': item['url'],
        'domain': item['domain'],
        'snippet': trunc(item['description'] or item['note'], 240),
        'created_at': item['created_at'],
        'added_by': repo.user_name(item['added_by']),
        'starred': bool(item['starred']),
        'archived': item['status'] == 'archived',
        'read': repo.is_read(item['id'], uid),
        'category': item['category'],
        'category_source': item['category_src'],
        'has_file': bool(item['file_id']) or item['kind'] == 'album',
        'preview_kind': _preview_kind(repo, item),
        'has_text': bool(item['content']),
        'remind_at': item['remind_at'],
    }


def _preview_kind(repo: Repo, item: dict[str, Any]) -> str:
    if item['kind'] == 'album':
        files = repo.list_files(item['id'])
        return files[0]['kind'] if files else 'album'
    return item['kind']


def full(repo: Repo, item: dict[str, Any], uid: int, is_owner: bool) -> dict[str, Any]:
    data = brief(repo, item, uid)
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
    repo.delete_item(item['id'])
    return web.Response(status=204)


def _file_of(repo: Repo, item: dict[str, Any], index: int) -> dict[str, Any] | None:
    if item['kind'] == 'album':
        files = repo.list_files(item['id'])
        return files[index] if 0 <= index < len(files) else None
    if index == 0 and item['file_id']:
        return {'kind': item['kind'], 'file_id': item['file_id'], 'file_name': item['file_name']}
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

    name = file['file_name'] or f"{file['kind']}-{item['id']}-{index}"
    ctype = mimetypes.guess_type(name)[0] or FILE_TYPES.get(file['kind'], 'application/octet-stream')
    return web.Response(
        body=buf.getvalue(),
        content_type=ctype,
        headers={
            'Content-Disposition': f"inline; filename*=UTF-8''{quote(name)}",
            'Cache-Control': 'private, max-age=3600',
        },
    )


async def meta(request: web.Request) -> web.Response:
    repo: Repo = request.app[REPO]
    rules = request.app[RULES]
    user = request[USER]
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
            'categories': [{'name': n, 'n': counts.get(n, 0)} for n in rules.names],
            'stats': stats,
        }
    )


def register(app: web.Application) -> None:
    app.router.add_get('/api/meta', meta)
    app.router.add_get('/api/items', list_items)
    app.router.add_get(r'/api/items/{id:\d+}', get_item)
    app.router.add_patch(r'/api/items/{id:\d+}', patch_item)
    app.router.add_delete(r'/api/items/{id:\d+}', delete_item)
    app.router.add_get(r'/api/items/{id:\d+}/file', item_file)
