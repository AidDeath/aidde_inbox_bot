import asyncio
from types import SimpleNamespace

import pytest

from inboxbot import transcribe
from inboxbot.db import connect
from inboxbot.repo import Repo


class FakeSegment:
    def __init__(self, text: str) -> None:
        self.text = text


class FakeModel:
    """Имитирует WhisperModel: сначала определяет язык, потом возвращает текст."""

    def __init__(self, detected: str, text: str) -> None:
        self.detected = detected
        self.text = text
        self.calls: list[str | None] = []

    def transcribe(self, audio, beam_size, vad_filter, language=None):
        self.calls.append(language)
        lang = language or self.detected
        return iter([FakeSegment(f' {self.text} ')]), SimpleNamespace(language=lang)


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'voice.db'))
    r.add_user(1, 'vanya', 'Ваня')
    return r


def test_english_is_kept_and_russian_fallback_used_for_other_languages(monkeypatch):
    model = FakeModel(detected='en', text='hello')
    monkeypatch.setattr(transcribe, '_model', model)
    assert transcribe._transcribe_sync(b'audio') == 'hello'
    assert model.calls == [None]

    model = FakeModel(detected='de', text='привет')
    monkeypatch.setattr(transcribe, '_model', model)
    assert transcribe._transcribe_sync(b'audio') == 'привет'
    assert model.calls == [None, 'ru']


def test_voice_transcript_is_stored_as_content(repo, monkeypatch):
    async def fake_download(bot, file_id):
        return b'ogg'

    monkeypatch.setattr(transcribe, 'download', fake_download)
    monkeypatch.setattr(transcribe, '_transcribe_sync', lambda data: 'купить молоко')
    iid = repo.add_item(kind='voice', title='Голосовое 5 с', file_id='v1', added_by=1)

    asyncio.run(transcribe.transcribe_item(None, repo, iid))

    item = repo.get_item(iid)
    assert item['content'] == 'купить молоко'
    assert item['title'] == 'купить молоко'
    assert repo.list_ids('all', '', 1) == [iid]


def test_only_voice_without_content_is_transcribed(repo, monkeypatch):
    calls = []

    async def fake_download(bot, file_id):
        calls.append(file_id)
        return b'x'

    monkeypatch.setattr(transcribe, 'download', fake_download)
    photo = repo.add_item(kind='photo', title='p', file_id='p1', added_by=1)
    done = repo.add_item(kind='voice', title='v', file_id='v2', content='уже есть', added_by=1)

    asyncio.run(transcribe.transcribe_item(None, repo, photo))
    asyncio.run(transcribe.transcribe_item(None, repo, done))
    assert calls == []


def test_empty_transcript_leaves_item_untouched(repo, monkeypatch):
    async def fake_download(bot, file_id):
        return b'x'

    monkeypatch.setattr(transcribe, 'download', fake_download)
    monkeypatch.setattr(transcribe, '_transcribe_sync', lambda data: '')
    iid = repo.add_item(kind='voice', title='v', file_id='v3', added_by=1)
    asyncio.run(transcribe.transcribe_item(None, repo, iid))
    assert repo.get_item(iid)['content'] == ''
