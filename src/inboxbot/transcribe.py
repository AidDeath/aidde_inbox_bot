import asyncio
import io
import logging
from pathlib import Path

from faster_whisper import WhisperModel

from .export import download
from .heavy import HEAVY
from .repo import Repo
from .ui import trunc

log = logging.getLogger(__name__)
MODEL_NAME = 'base'
MAX_SECONDS = 60
LANGS = ('ru', 'en')
_model: WhisperModel | None = None
_model_dir = Path('data/models')


def set_model_dir(path: Path) -> None:
    global _model_dir
    _model_dir = Path(path)


def _load() -> WhisperModel:
    global _model
    if _model is None:
        log.info('loading whisper %s from %s', MODEL_NAME, _model_dir)
        _model = WhisperModel(MODEL_NAME, device='cpu', compute_type='int8', cpu_threads=2, download_root=str(_model_dir))
    return _model


def _transcribe_sync(data: bytes) -> str:
    model = _load()
    segments, info = model.transcribe(io.BytesIO(data), beam_size=1, vad_filter=True)
    if info.language not in LANGS:
        # Неуверенное определение языка: для голосовых чаще всего русский.
        segments, info = model.transcribe(io.BytesIO(data), beam_size=1, vad_filter=True, language='ru')
    return ' '.join(s.text.strip() for s in segments).strip()


async def transcribe_item(bot, repo: Repo, iid: int) -> None:
    item = repo.get_item(iid)
    if item is None or item['kind'] != 'voice' or item['content'] or not item['file_id']:
        return
    data = await download(bot, item['file_id'])
    if not data:
        return
    async with HEAVY:
        text = await asyncio.to_thread(_transcribe_sync, data)
    if text and repo.get_item(iid)['content'] == '':
        repo.update_item(iid, title=trunc(text, 120), content=text)
        log.info('transcript stored for item %s', iid)
