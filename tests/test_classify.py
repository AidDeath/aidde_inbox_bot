from pathlib import Path

import pytest

from inboxbot.classify import NaiveBayes, apply_auto, load_rules, rule_category, tokens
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
    assert 'Разработка' in rules.names
    assert rules.kinds.get('photo') == 'Медиа'


def test_domain_beats_keyword(rules):
    item = {'kind': 'link', 'domain': 'gist.github.com', 'title': 'купить цену', 'description': '', 'note': ''}
    assert rule_category(rules, item) == 'Разработка'


def test_keywords_score(rules):
    item = {'kind': 'note', 'domain': '', 'title': 'Купить молоко, цена 100', 'description': '', 'note': ''}
    assert rule_category(rules, item) == 'Покупки'


def test_kind_fallback_and_none(rules):
    assert rule_category(rules, {'kind': 'photo', 'domain': '', 'title': 'x', 'description': '', 'note': ''}) == 'Медиа'
    assert rule_category(rules, {'kind': 'note', 'domain': '', 'title': 'x', 'description': '', 'note': ''}) is None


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


def test_model_needs_enough_labels(repo, rules):
    iid = repo.add_item(kind='note', title='рецепт борща', note='рецепт борща', added_by=1)
    apply_auto(repo, rules, iid)
    assert repo.get_item(iid)['category'] is None


def test_category_list_and_counts(repo):
    a = repo.add_item(kind='note', title='a', note='a', added_by=1)
    repo.set_category(a, 'Дом', 'manual')
    assert repo.list_ids('cat', 'Дом', 1) == [a]
    assert repo.category_counts() == [{'name': 'Дом', 'n': 1}]


def test_tokens_include_domain(rules):
    toks = tokens({'domain': 'Habr.com', 'title': 'Тест', 'description': '', 'note': ''})
    assert 'domain:habr.com' in toks
