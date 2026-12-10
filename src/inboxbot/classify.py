import math
import re
import tomllib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .repo import Repo

RULES_FILE = Path(__file__).with_name('categories.toml')
HASHTAG = re.compile(r'(?<![\w#])#([\w\-]{2,40})')
WORD = re.compile(r'\w{3,}')
HASHTAG_POINTS = 5
DOMAIN_POINTS = 3
MIN_TRAIN = 5
MIN_CONFIDENCE = 0.6
FALLBACK_CATEGORY = 'Пометки'
LOCKED_SOURCES = ('manual', 'hashtag')


@dataclass
class Category:
    name: str
    domains: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    icon: str = ''
    aliases: list[str] = field(default_factory=list)


@dataclass
class Rules:
    categories: list[Category]
    kinds: dict[str, str]

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.categories]

    def icon(self, name: str) -> str:
        for cat in self.categories:
            if cat.name == name:
                return cat.icon
        return ''


def load_rules(path: Path = RULES_FILE) -> Rules:
    data = tomllib.loads(path.read_text(encoding='utf-8'))
    categories = [
        Category(
            name,
            [d.lower() for d in spec.get('domains', [])],
            [k.lower() for k in spec.get('keywords', [])],
            str(spec.get('icon', '')),
            [a.casefold() for a in spec.get('aliases', [])],
        )
        for name, spec in data.get('categories', {}).items()
    ]
    return Rules(categories, dict(data.get('kinds', {})))


def hashtags(text: str) -> list[str]:
    return [m.group(1).casefold() for m in HASHTAG.finditer(text or '')]


def hashtag_category(rules: Rules, name: str) -> str | None:
    key = name.casefold().lstrip('#')
    for cat in rules.categories:
        if cat.name.casefold() == key or key in cat.aliases:
            return cat.name
    return None


def _text(item: dict[str, Any]) -> str:
    return ' '.join(p for p in (item.get('title'), item.get('description'), item.get('note')) if p).lower()


def rule_category(rules: Rules, item: dict[str, Any]) -> tuple[str, str] | None:
    domain = (item.get('domain') or '').lower()
    text = _text(item)
    tagged = {hashtag_category(rules, h) for h in hashtags(text)} - {None}
    best: tuple[str, str] | None = None
    best_score = 0
    for cat in rules.categories:
        score = 0
        source = 'rule'
        if cat.name in tagged:
            score += HASHTAG_POINTS
            source = 'hashtag'
        if domain and any(domain == d or domain.endswith('.' + d) for d in cat.domains):
            score += DOMAIN_POINTS
        score += sum(1 for k in cat.keywords if k in text)
        if score > best_score:
            best, best_score = (cat.name, source), score
    if best:
        return best
    kind = rules.kinds.get(item.get('kind'))
    return (kind, 'rule') if kind else None


def tokens(item: dict[str, Any]) -> list[str]:
    toks = WORD.findall(_text(item))
    if item.get('domain'):
        toks.append('domain:' + item['domain'].lower())
    return toks


class NaiveBayes:
    def __init__(self) -> None:
        self.class_docs: Counter[str] = Counter()
        self.word_counts: dict[str, Counter[str]] = defaultdict(Counter)
        self.vocab: set[str] = set()

    def fit(self, samples: list[tuple[list[str], str]]) -> 'NaiveBayes':
        for toks, label in samples:
            self.class_docs[label] += 1
            self.word_counts[label].update(toks)
            self.vocab.update(toks)
        return self

    def predict(self, toks: list[str]) -> tuple[str, float] | None:
        if not self.class_docs:
            return None
        total_docs = sum(self.class_docs.values())
        v = len(self.vocab) or 1
        scores: dict[str, float] = {}
        for label, n in self.class_docs.items():
            counts = self.word_counts[label]
            total_words = sum(counts.values())
            s = math.log(n / total_docs)
            for t in toks:
                s += math.log((counts[t] + 1) / (total_words + v))
            scores[label] = s
        top = max(scores.values())
        probs = {label: math.exp(s - top) for label, s in scores.items()}
        z = sum(probs.values())
        best = max(probs, key=probs.get)
        return best, probs[best] / z


def auto_category(rules: Rules, repo: Repo, item: dict[str, Any]) -> tuple[str, str] | None:
    rule = rule_category(rules, item)
    if rule:
        return rule
    labeled = repo.labeled_items()
    if len(labeled) >= MIN_TRAIN:
        model = NaiveBayes().fit([(tokens(i), i['category']) for i in labeled])
        pred = model.predict(tokens(item))
        if pred and pred[1] >= MIN_CONFIDENCE:
            return pred[0], 'model'
    if item.get('kind') == 'note':
        return FALLBACK_CATEGORY, 'rule'
    return None


def apply_auto(repo: Repo, rules: Rules, iid: int) -> None:
    item = repo.get_item(iid)
    if item is None or item['category_src'] in LOCKED_SOURCES:
        return
    result = auto_category(rules, repo, item)
    if result:
        repo.set_category(iid, result[0], result[1])


def migrate_legacy_tags(repo: Repo, rules: Rules) -> None:
    """Старые теги, совпавшие с названием категории, становятся категорией. Остальные теги удаляются."""
    pairs = repo.legacy_tag_pairs()
    if pairs is None:
        return
    for iid, name in pairs:
        cat = hashtag_category(rules, name)
        item = repo.get_item(iid)
        if cat and item and item['category_src'] != 'manual':
            repo.set_category(iid, cat, 'hashtag')
    repo.drop_legacy_tags()
