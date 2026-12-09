import asyncio
from types import SimpleNamespace

import pytest

from inboxbot.classify import load_rules
from inboxbot.db import connect
from inboxbot.handlers import capture
from inboxbot.repo import Repo


class FakeMessage:
    def __init__(self, message_id: int, file_id: str, caption: str | None = None) -> None:
        self.message_id = message_id
        self.photo = [SimpleNamespace(file_id=file_id)]
        self.animation = self.document = self.video = self.video_note = self.voice = self.audio = None
        self.caption = caption
        self.replies: list[str] = []

    async def reply(self, text: str) -> None:
        self.replies.append(text)


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'album.db'))
    r.add_user(1, 'vanya', 'Ваня')
    return r


def test_album_is_saved_as_one_item_with_caption_from_any_part(repo, monkeypatch):
    monkeypatch.setattr(capture, 'ALBUM_WAIT', 0)
    later = FakeMessage(11, 'f2')
    first = FakeMessage(10, 'f1', caption='Ремонт #дом')
    capture.albums['group-1'] = [later, first]

    asyncio.run(capture.flush_album('group-1', None, repo, load_rules(), 1))

    items = repo.list_ids('all', '', 1)
    assert len(items) == 1
    item = repo.get_item(items[0])
    assert item['kind'] == 'album'
    assert item['title'] == 'Ремонт #дом'
    files = repo.list_files(item['id'])
    assert [f['file_id'] for f in files] == ['f1', 'f2']
    assert first.replies and 'альбом' in first.replies[0]
    assert 'group-1' not in capture.albums


def test_album_without_caption_gets_default_title(repo, monkeypatch):
    monkeypatch.setattr(capture, 'ALBUM_WAIT', 0)
    capture.albums['group-2'] = [FakeMessage(20, 'a'), FakeMessage(21, 'b')]
    asyncio.run(capture.flush_album('group-2', None, repo, load_rules(), 1))
    item = repo.get_item(repo.list_ids('all', '', 1)[0])
    assert item['title'] == 'Альбом из 2'


def test_album_files_are_listed_in_order_and_deleted_with_item(repo):
    iid = repo.add_item(kind='album', title='x', added_by=1)
    repo.add_files(iid, [{'kind': 'photo', 'file_id': 'p', 'file_name': None}, {'kind': 'video', 'file_id': 'v', 'file_name': 'a.mp4'}])
    assert [f['kind'] for f in repo.list_files(iid)] == ['photo', 'video']
    repo.delete_item(iid)
    assert repo.list_files(iid) == []


def test_set_aux_keeps_several_message_ids(repo):
    repo.set_view(1, 'all', '', 0, 100, 5)
    repo.set_aux(1, [7, 8, 9])
    assert repo.get_view(1)['aux_msg_id'] == '7,8,9'
    repo.set_aux(1, 4)
    assert str(repo.get_view(1)['aux_msg_id']) == '4'
