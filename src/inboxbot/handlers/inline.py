from aiogram import Router
from aiogram.types import InlineQuery, InlineQueryResultArticle, InputTextMessageContent

from ..repo import Repo
from ..ui import esc, trunc

router = Router(name='inline')


@router.inline_query()
async def on_inline(query: InlineQuery, repo: Repo, user: dict) -> None:
    text = query.query.strip()
    ids = repo.search_ids(text)[:20] if text else repo.list_ids('all', '', user['tg_id'])[:10]
    results = []
    for iid in ids:
        item = repo.get_item(iid)
        if item is None:
            continue
        if item['category'] == 'Секреты' or item.get('password_hash'):
            body = f"🔐 {item['title']}"
        else:
            body = item['url'] or item['note'] or item['title']
        results.append(
            InlineQueryResultArticle(
                id=str(iid),
                title=trunc(item['title'] or '(без названия)', 60),
                description=f"#{iid} · {item['domain'] or item['kind']}",
                input_message_content=InputTextMessageContent(message_text=esc(trunc(body, 3000))),
            )
        )
    await query.answer(results, cache_time=5, is_personal=True)
