import io
import json
import logging
import re
import zipfile
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from aiogram import Bot

from . import storage
from .repo import Repo

log = logging.getLogger(__name__)
PART_LIMIT = 40 * 1024 * 1024
MAX_DOWNLOAD = 20 * 1024 * 1024
EXTENSIONS = {
    'photo': '.jpg',
    'video': '.mp4',
    'video_note': '.mp4',
    'animation': '.mp4',
    'voice': '.ogg',
    'audio': '.mp3',
}


def render_markdown(item: dict[str, Any], added_by: str, files: list[str]) -> str:
    def q(value: Any) -> str:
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
    if item.get('password_hash'):
        parts = ['🔒 Содержимое защищено PIN-кодом']
    else:
        parts = [p.strip() for p in (item['description'], item['note'], item['content']) if p and p.strip()]
    if files:
        parts.append('\n'.join(f'- [{name}]({name})' for name in files))
    return '\n'.join(front) + '\n\n'.join(parts) + '\n'


def _safe_name(name: str) -> str:
    return re.sub(r'[^\w.\-]+', '_', name).strip('_')[:100] or 'file'


async def download(bot: Bot, file_id: str) -> bytes | None:
    try:
        tg_file = await bot.get_file(file_id)
        if tg_file.file_size and tg_file.file_size > MAX_DOWNLOAD:
            return None
        buf = io.BytesIO()
        await bot.download_file(tg_file.file_path, destination=buf)
        return buf.getvalue()
    except Exception:
        log.info('cannot download %s', file_id, exc_info=True)
        return None


def _new_part() -> tuple[io.BytesIO, zipfile.ZipFile]:
    buf = io.BytesIO()
    return buf, zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED)


async def export_parts(repo: Repo, bot: Bot, stats: dict[str, int]) -> AsyncIterator[bytes]:
    """Отдаёт zip-части экспорта по PART_LIMIT. stats заполняется: записи, файлы, не скачано."""
    stats.update(items=0, files=0, missing=0)
    buf, zf = _new_part()
    for item in repo.all_items():
        files = repo.list_files(item['id']) if item['kind'] == 'album' else []
        if item['file_id']:
            files = [{'kind': item['kind'], 'file_id': item['file_id'], 'file_name': item['file_name']}]
        if item.get('storage_path'):
            files = [
                {
                    'kind': item['kind'],
                    'file_id': None,
                    'file_name': item['file_name'],
                    'storage_path': item['storage_path'],
                }
            ]
        if item.get('password_hash'):
            files = []
        paths: list[str] = []
        for pos, f in enumerate(files):
            ext = EXTENSIONS.get(f['kind'], '')
            name = _safe_name(f['file_name'] or f'{f["kind"]}-{pos + 1}{ext}')
            path = f'files/{item["id"]:05d}/{pos + 1:02d}-{name}'
            if f.get('storage_path'):
                data = storage.read(f['storage_path'])
            else:
                data = await download(bot, f["file_id"])
            if data is None:
                stats['missing'] += 1
                continue
            zf.writestr(path, data)
            paths.append(path)
            stats['files'] += 1
        zf.writestr(
            f'{item["id"]:05d}.md',
            render_markdown(item, repo.user_name(item['added_by']), paths),
        )
        stats['items'] += 1
        if buf.tell() > PART_LIMIT:
            zf.close()
            yield buf.getvalue()
            buf, zf = _new_part()
    zf.close()
    yield buf.getvalue()
