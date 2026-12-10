import sqlite3

import pytest

from inboxbot.classify import (
    NaiveBayes,
    apply_auto,
    hashtag_category,
    load_rules,
    migrate_legacy_tags,
    rule_category,
    tokens,
)
from inboxbot.db import connect
from inboxbot.repo import Repo

RULES_TOML = """
[categories."Разработка"]
domains = ["github.com"]
keywords = ["python", "sqlite"]

[categories."Покупки"]
keywords = ["купить", "цена"]

[kinds]
photo = "Медиа"
"""


@pytest.fixture
def rules(tmp_path):
    path = tmp_path / 'rules.toml'
    path.write_text(RULES_TOML, encoding='utf-8')
    return load_rules(path)


@pytest.fixture
def repo(tmp_path):
    r = Repo(connect(tmp_path / 'test.db'))
    r.add_user(1, 'vanya', 'Ваня')
    return r


def test_shipped_rules_file_loads():
    rules = load_rules()
    assert rules.names == [
        'Планы', 'Секреты', 'Медиа', 'Покупки', 'IT пометки', 'Авто', 'Фильмы', 'Книги', 'Музыка', 'Пометки',
    ]
    assert rules.kinds.get('photo') == 'Медиа'
    assert 'note' not in rules.kinds


def test_hashtag_wins_and_is_case_insensitive():
    shipped = load_rules()
    item = {'kind': 'link', 'domain': 'ozon.ru', 'title': 'Тест', 'description': '', 'note': 'Смотрю #ФИЛЬМЫ'}
    assert rule_category(shipped, item) == ('Фильмы', 'hashtag')
    assert hashtag_category(shipped, '#Книги') == 'Книги'
    assert hashtag_category(shipped, 'сериалы') is None


def test_it_category_by_domain_keyword_and_alias():
    shipped = load_rules()
    repo = {'kind': 'link', 'domain': 'github.com', 'title': 'repo', 'description': '', 'note': ''}
    assert rule_category(shipped, repo) == ('IT пометки', 'rule')
    note = {'kind': 'note', 'domain': '', 'title': 'Упал сервер', 'description': '', 'note': 'Упал сервер, смотрю логи'}
    assert rule_category(shipped, note) == ('IT пометки', 'rule')
    assert hashtag_category(shipped, '#it') == 'IT пометки'
    assert hashtag_category(shipped, 'айти') == 'IT пометки'
    assert hashtag_category(shipped, '#IT') == 'IT пометки'


def test_auto_category_rules():
    shipped = load_rules()
    note = {'kind': 'note', 'domain': '', 'title': 'Замена масла', 'description': '', 'note': 'Пробег 120 тыс, техосмотр в марте'}
    assert rule_category(shipped, note) == ('Авто', 'rule')
    site = {'kind': 'link', 'domain': 'drive2.ru', 'title': 'Бортжурнал', 'description': '', 'note': ''}
    assert rule_category(shipped, site) == ('Авто', 'rule')
    assert shipped.icon('Авто') == '🚗'


def test_shipped_domain_and_kind_rules():
    shipped = load_rules()
    shop = {'kind': 'link', 'domain': 'ozon.ru', 'title': 'Кроссовки', 'description': '', 'note': ''}
    assert rule_category(shipped, shop) == ('Покупки', 'rule')
    note = {'kind': 'note', 'domain': '', 'title': 'abc def', 'description': '', 'note': 'abc def'}
    assert rule_category(shipped, note) is None


def test_domain_beats_keyword(rules):
    item = {'kind': 'link', 'domain': 'gist.github.com', 'title': 'купить цену', 'description': '', 'note': ''}
    assert rule_category(rules, item) == ('Разработка', 'rule')


def test_keywords_score(rules):
    item = {'kind': 'note', 'domain': '', 'title': 'Купить молоко, цена 100', 'description': '', 'note': ''}
    assert rule_category(rules, item) == ('Покупки', 'rule')


def test_kind_fallback_and_none(rules):
    photo = {'kind': 'photo', 'domain': '', 'title': 'x', 'description': '', 'note': ''}
    assert rule_category(rules, photo) == ('Медиа', 'rule')
    plain = {'kind': 'note', 'domain': '', 'title': 'x', 'description': '', 'note': 'x'}
    assert rule_category(rules, plain) is None


def test_naive_bayes_learns_split():
    samples = [
        (['налог', 'декларация', 'банк'], 'Финансы'),
        (['вклад', 'банк', 'процент'], 'Финансы'),
        (['рецепт', 'борщ', 'свекла'], 'Дом'),
        (['рецепт', 'пирог', 'мука'], 'Дом'),
    ]
    model = NaiveBayes().fit(samples)
    label, prob = model.predict(['банк', 'процент'])
    assert label == 'Финансы' and prob > 0.5
    assert model.predict(['пирог'])[0] == 'Дом'


def test_apply_auto_uses_rule_and_keeps_manual(repo, rules):
    iid = repo.add_item(kind='note', title='python tips', note='python tips', added_by=1)
    apply_auto(repo, rules, iid)
    item = repo.get_item(iid)
    assert (item['category'], item['category_src']) == ('Разработка', 'rule')

    repo.set_category(iid, 'Покупки', 'manual')
    apply_auto(repo, rules, iid)
    assert repo.get_item(iid)['category'] == 'Покупки'


def test_hashtag_category_is_not_overridden_by_rules(repo):
    shipped = load_rules()
    iid = repo.add_item(kind='link', title='x', note='#книги про python', added_by=1)
    apply_auto(repo, shipped, iid)
    assert repo.get_item(iid)['category'] == 'Книги'
    assert repo.get_item(iid)['category_src'] == 'hashtag'
    repo.update_item(iid, note='ничего')
    apply_auto(repo, shipped, iid)
    assert repo.get_item(iid)['category'] == 'Книги'


def test_note_falls_back_to_pometki_without_labels(repo, rules):
    iid = repo.add_item(kind='note', title='рецепт борща', note='рецепт борща', added_by=1)
    apply_auto(repo, rules, iid)
    item = repo.get_item(iid)
    assert (item['category'], item['category_src']) == ('Пометки', 'rule')


def test_model_overrides_fallback_when_confident(repo, rules, monkeypatch):
    monkeypatch.setattr('inboxbot.classify.MIN_TRAIN', 1)
    monkeypatch.setattr('inboxbot.classify.MIN_CONFIDENCE', 0.0)
    sample = repo.add_item(kind='note', title='кино трейлер', note='кино трейлер', added_by=1)
    repo.set_category(sample, 'Фильмы', 'manual')

    iid = repo.add_item(kind='note', title='кино', note='кино', added_by=1)
    apply_auto(repo, rules, iid)
    item = repo.get_item(iid)
    assert item['category'] == 'Фильмы' and item['category_src'] == 'model'


def test_category_list_and_counts(repo):
    a = repo.add_item(kind='note', title='a', note='a', added_by=1)
    repo.set_category(a, 'Дом', 'manual')
    assert repo.list_ids('cat', 'Дом', 1) == [a]
    assert repo.category_counts() == [{'name': 'Дом', 'n': 1}]


def test_tokens_include_domain(rules):
    toks = tokens({'domain': 'Habr.com', 'title': 'Тест', 'description': '', 'note': ''})
    assert 'domain:habr.com' in toks


def test_legacy_tags_become_categories(tmp_path):
    path = tmp_path / 'legacy.db'
    conn = connect(path)
    conn.executescript(
        """
        CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
        CREATE TABLE item_tags (item_id INTEGER NOT NULL, tag_id INTEGER NOT NULL, PRIMARY KEY (item_id, tag_id));
        INSERT INTO tags (id, name) VALUES (1, 'фильмы'), (2, 'work');
        """
    )
    r = Repo(conn)
    r.add_user(1, 'vanya', 'Ваня')
    a = r.add_item(kind='note', title='a', note='a', added_by=1)
    b = r.add_item(kind='note', title='b', note='b', added_by=1)
    conn.execute('INSERT INTO item_tags VALUES (?, 1)', (a,))
    conn.execute('INSERT INTO item_tags VALUES (?, 2)', (a,))
    conn.execute('INSERT INTO item_tags VALUES (?, 2)', (b,))
    migrate_legacy_tags(r, load_rules())
    assert r.get_item(a)['category'] == 'Фильмы'
    assert r.get_item(a)['category_src'] == 'hashtag'
    assert r.get_item(b)['category'] is None
    assert r.legacy_tag_pairs() is None
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='item_tags'").fetchone()[0] == 0
    sqlite3.connect(path).close()


def test_reminders_category_is_merged_into_plans(tmp_path):
    path = tmp_path / 'merge.db'
    conn = connect(path)
    conn.execute(
        "INSERT INTO items (kind, title, note, category, category_src, added_by, created_at) "
        "VALUES ('note','x','x','Напоминания','manual',1,0)"
    )
    conn.close()

    conn = connect(path)
    row = conn.execute("SELECT category, category_src FROM items").fetchone()
    assert (row[0], row[1]) == ('Планы', 'manual')
