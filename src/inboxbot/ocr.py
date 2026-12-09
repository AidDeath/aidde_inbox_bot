import asyncio
import functools
import logging
import shutil
import subprocess

log = logging.getLogger(__name__)
WANTED_LANGS = ('rus', 'eng')
OCR_TIMEOUT = 60
_lock = asyncio.Semaphore(1)


@functools.lru_cache(maxsize=1)
def languages() -> str | None:
    """Языки для tesseract, которые реально установлены. None, если tesseract нет."""
    if shutil.which('tesseract') is None:
        return None
    try:
        out = subprocess.run(['tesseract', '--list-langs'], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    available = {line.strip() for line in out.splitlines()[1:]}
    chosen = [lang for lang in WANTED_LANGS if lang in available]
    return '+'.join(chosen) if chosen else None


async def recognize(image: bytes) -> str:
    langs = languages()
    if not langs:
        return ''
    async with _lock:
        proc = await asyncio.create_subprocess_exec(
            'tesseract', 'stdin', 'stdout', '-l', langs,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(image), OCR_TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            log.warning('OCR timed out')
            return ''
    lines = (line.strip() for line in out.decode('utf-8', 'replace').splitlines())
    return '\n'.join(line for line in lines if line)


async def ocr_item(bot, repo, iid: int) -> None:
    """Распознаёт текст на фото записи (или всех фото альбома) и кладёт его в содержимое."""
    from .export import download

    if languages() is None:
        return
    item = repo.get_item(iid)
    if item is None or item['content']:
        return
    if item['kind'] == 'album':
        files = repo.list_files(iid)
    elif item['kind'] == 'photo':
        files = [{'kind': 'photo', 'file_id': item['file_id']}]
    else:
        return
    texts = []
    for f in files:
        if f['kind'] != 'photo':
            continue
        data = await download(bot, f['file_id'])
        if data:
            text = await recognize(data)
            if text:
                texts.append(text)
    if texts and repo.get_item(iid)['content'] == '':
        repo.update_item(iid, content='\n\n'.join(texts))
        log.info('OCR stored for item %s', iid)
