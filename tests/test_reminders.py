from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from inboxbot.reminders import parse_reminder, presets

MSK = ZoneInfo('Europe/Moscow')
NOW = datetime(2026, 3, 10, 8, 0, tzinfo=MSK)  # вторник


def at(*args) -> datetime:
    return datetime(*args, tzinfo=MSK)


@pytest.mark.parametrize(
    'text, expected',
    [
        ('через 2 часа', at(2026, 3, 10, 10, 0)),
        ('через 40 минут', at(2026, 3, 10, 8, 40)),
        ('через полчаса', at(2026, 3, 10, 8, 30)),
        ('через полтора часа', at(2026, 3, 10, 9, 30)),
        ('через час', at(2026, 3, 10, 9, 0)),
        ('через 3 дня', at(2026, 3, 13, 8, 0)),
        ('через 2 недели', at(2026, 3, 24, 8, 0)),
        ('завтра в 9', at(2026, 3, 11, 9, 0)),
        ('завтра', at(2026, 3, 11, 9, 0)),
        ('послезавтра к 18:30', at(2026, 3, 12, 18, 30)),
        ('сегодня в 9', at(2026, 3, 10, 9, 0)),
        ('в пятницу в 10', at(2026, 3, 13, 10, 0)),
        ('в понедельник', at(2026, 3, 16, 9, 0)),
        ('12.03', at(2026, 3, 12, 9, 0)),
        ('12.03.2027', at(2027, 3, 12, 9, 0)),
        ('12 марта в 14:00', at(2026, 3, 12, 14, 0)),
        ('1 января 2027 в 10', at(2027, 1, 1, 10, 0)),
        ('в 18:00', at(2026, 3, 10, 18, 0)),
        ('в 07:00', at(2026, 3, 11, 7, 0)),
        ('созвон в 15:30, не забыть', at(2026, 3, 10, 15, 30)),
    ],
)
def test_parse_known_phrases(text, expected):
    assert parse_reminder(text, NOW) == expected


@pytest.mark.parametrize(
    'text',
    [
        '',
        'купить 3 молока',
        '10 минут чтения',
        'в 3',
        'версия 1.2.3',
        'посмотреть https://example.com/2024/03/12',
        'просто заметка без времени',
    ],
)
def test_no_false_positives(text):
    assert parse_reminder(text, NOW) is None


def test_past_date_moves_to_next_year():
    now = at(2026, 3, 12, 10, 0)
    assert parse_reminder('12.03', now) == at(2027, 3, 12, 9, 0)


def test_past_explicit_year_is_ignored():
    assert parse_reminder('12.03.2020', NOW) is None


def test_same_weekday_means_next_week():
    monday = at(2026, 3, 16, 8, 0)
    assert parse_reminder('в понедельник', monday) == at(2026, 3, 23, 9, 0)


def test_timezone_is_preserved():
    result = parse_reminder('завтра в 9', NOW)
    assert result.tzinfo is not None
    assert result.utcoffset() == timedelta(hours=3)


def test_presets_are_in_the_future_and_sorted_by_use():
    items = presets(NOW)
    assert [code for code, _, _ in items] == ['p1h', 'tm9', 'p3d', 'mon']
    assert all(when > NOW for _, _, when in items)
    assert items[1][2] == at(2026, 3, 11, 9, 0)
    assert items[3][2] == at(2026, 3, 16, 9, 0)


@pytest.mark.parametrize(
    'text, expected',
    [
        ('Через три минуты напомни сделать отчёт.', at(2026, 3, 10, 8, 3)),
        ('через двадцать пять минут', at(2026, 3, 10, 8, 25)),
        ('через одну минуту', at(2026, 3, 10, 8, 1)),
        ('через минуту', at(2026, 3, 10, 8, 1)),
        ('через два дня', at(2026, 3, 12, 8, 0)),
        ('через день', at(2026, 3, 11, 8, 0)),
        ('через десять часов', at(2026, 3, 10, 18, 0)),
    ],
)
def test_word_numerals(text, expected):
    assert parse_reminder(text, NOW) == expected


def test_nonsense_number_word_is_not_parsed():
    assert parse_reminder('через несколько минут', NOW) is None
