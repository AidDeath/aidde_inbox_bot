import asyncio
import logging

from .classify import Rules, apply_auto
from .fetch import domain_of, extract_urls, fetch_preview, normalize_url, url_hash
from .repo import Repo
from .ui import trunc

log = logging.getLogger(__name__)
background: set[asyncio.Task] = set()


def spawn(coro) -> None:
    task = asyncio.create_task(coro)
    background.add(task)
    task.add_done_callback(background.discard)


def create_text_item(repo: Repo, rules: Rules, uid: int, text: str) -> tuple[dict, bool]:
    """Сохраняет ссылку или заметку. Возвращает запись и признак, что она новая."""
    urls = extract_urls(text)
    if urls:
        url = normalize_url(urls[0])
        existing = repo.get_item_by_hash(url_hash(url))
        if existing:
            return existing, False
        # Если ссылка стоит первой строкой, заголовком станет название страницы.
        # Если сначала идёт текст, заголовком остаётся он.
        first_line = text.strip().splitlines()[0] if text.strip() else ''
        link_first = any(first_line.startswith(u) for u in urls)
        body = text
        for found in urls:
            body = body.replace(found, ' ')
        own = ' '.join(body.split())
        title = url if link_first or not own else trunc(own.splitlines()[0], 120)
        iid = repo.add_item(
            kind='link',
            url=url,
            url_hash=url_hash(url),
            domain=domain_of(url),
            title=title,
            note=text,
            added_by=uid,
        )
    else:
        first = text.strip().splitlines()[0]
        iid = repo.add_item(kind='note', title=trunc(first, 120), note=text, added_by=uid)
    apply_auto(repo, rules, iid)
    return repo.get_item(iid), True


async def fetch_link(repo: Repo, rules: Rules, iid: int) -> str | None:
    """Подтягивает заголовок, описание и текст страницы. Возвращает новый заголовок или None."""
    item = repo.get_item(iid)
    try:
        preview = await fetch_preview(item['url'])
    except Exception:
        log.info('preview failed for %s', item['url'], exc_info=True)
        preview = None
    title = None
    if preview is not None:
        # Если человек написал свой текст, его заголовок не перезаписываем названием страницы.
        own_text = bool(item['title']) and item['title'] != item['url']
        title = item['title'] if own_text else (preview.title or item['title'])
        repo.update_item(
            iid,
            title=title,
            description=trunc(preview.description, 1000),
            content=preview.content,
            image_url=preview.image_url,
            domain=preview.domain or item['domain'],
        )
    apply_auto(repo, rules, iid)
    return title
