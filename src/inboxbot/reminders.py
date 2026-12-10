import re
from datetime import datetime, time as dtime, timedelta

URL = re.compile(r'https?://\S+')

INTERVAL = re.compile(
    r'\bчерез\s+(?:(полчас\w*)|(полтора\s+часа)'
    r'|(?:(?P<num>\d+|[а-яё]+(?:\s+[а-яё]+)?)\s+)?'
    r'(?P<unit>минут\w*|мин\w*|час\w*|дн\w*|день|недел\w*|месяц\w*))\b',
    re.IGNORECASE,
)

NUMBER_WORDS = {
    'ноль': 0, 'один': 1, 'одна': 1, 'одно': 1, 'одну': 1, 'два': 2, 'две': 2, 'три': 3, 'четыре': 4,
    'пять': 5, 'шесть': 6, 'семь': 7, 'восемь': 8, 'девять': 9, 'десять': 10,
    'одиннадцать': 11, 'двенадцать': 12, 'тринадцать': 13, 'четырнадцать': 14,
    'пятнадцать': 15, 'шестнадцать': 16, 'семнадцать': 17, 'восемнадцать': 18,
    'девятнадцать': 19, 'двадцать': 20, 'тридцать': 30, 'сорок': 40,
    'пятьдесят': 50, 'шестьдесят': 60, 'семьдесят': 70, 'восемьдесят': 80,
    'девяносто': 90, 'сто': 100,
}


def parse_amount(raw: str | None) -> int | None:
    """'3' или 'двадцать пять' → число. None, если это не числительное."""
    if not raw:
        return None
    raw = raw.strip().lower()
    if raw.isdigit():
        return int(raw)
    total = 0
    for word in raw.split():
        if word not in NUMBER_WORDS:
            return None
        total += NUMBER_WORDS[word]
    return total or None
DATE_DOT = re.compile(r'(?<![\d.])(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?(?![\d.])')
DATE_WORD = re.compile(
    r'(?<!\d)(\d{1,2})\s+'
    r'(январ\w*|феврал\w*|март\w*|апрел\w*|ма[йя]|июн\w*|июл\w*|август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*)'
    r'(?:\s+(\d{4}))?',
    re.IGNORECASE,
)
RELATIVE_DAY = re.compile(r'\b(сегодня|завтра|послезавтра)\b', re.IGNORECASE)
WEEKDAY = re.compile(
    r'\b(?:в|во)\s+(?:следующ\w+\s+)?'
    r'(понедельник\w*|вторник\w*|сред\w+|четверг\w*|пятниц\w+|суббот\w+|воскресень\w+)',
    re.IGNORECASE,
)
TIME_COLON = re.compile(r'(?<!\d)(\d{1,2}):(\d{2})(?!\d)')
TIME_WORD = re.compile(
    r'(?<!\d)(?:в|к|во)\s+(\d{1,2})(?:\s*(утра|вечера|дня|ночи))?'
    r'(?!\s*(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр|[-./]\d))',
    re.IGNORECASE,
)

MONTH_PREFIX = {
    'январ': 1, 'феврал': 2, 'март': 3, 'апрел': 4, 'май': 5, 'мая': 5,
    'июн': 6, 'июл': 7, 'август': 8, 'сентябр': 9, 'октябр': 10, 'ноябр': 11, 'декабр': 12,
}
WEEKDAY_INDEX = {
    'пон': 0, 'вто': 1, 'сре': 2, 'чет': 3, 'пят': 4, 'суб': 5, 'вос': 6,
}
DEFAULT_HOUR = 9
DEFAULT_MINUTE = 0


def _month(text: str) -> int | None:
    low = text.lower()
    for prefix, number in MONTH_PREFIX.items():
        if low.startswith(prefix):
            return number
    return None


def _weekday(text: str) -> int:
    return WEEKDAY_INDEX[text.lower()[:3]]


def _at(day, hour: int, minute: int, tz) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)


def _time(text: str, allow_bare_hour: bool) -> tuple[int, int] | None:
    m = TIME_COLON.search(text)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
        if hour < 24 and minute < 60:
            return hour, minute
    m = TIME_WORD.search(text)
    if m:
        hour = int(m.group(1))
        suffix = (m.group(2) or '').lower()
        if not suffix and not allow_bare_hour:
            return None
        if hour > 23:
            return None
        if suffix in ('вечера', 'дня') and hour < 12:
            hour += 12
        if suffix == 'ночи' and hour == 12:
            hour = 0
        return hour, 0
    return None


def _next_weekday(now: datetime, index: int) -> datetime:
    delta = (index - now.weekday()) % 7 or 7
    return now + timedelta(days=delta)


def _safe_year(dt: datetime, years: int) -> datetime:
    try:
        return dt.replace(year=dt.year + years)
    except ValueError:
        return dt.replace(year=dt.year + years, day=28)


def parse_reminder(text: str, now: datetime) -> datetime | None:
    """Возвращает момент напоминания (в часовом поясе now) или None."""
    if not text:
        return None
    text = URL.sub(' ', text)
    tz = now.tzinfo

    m = INTERVAL.search(text)
    if m:
        if m.group(1):
            return now + timedelta(minutes=30)
        if m.group(2):
            return now + timedelta(minutes=90)
        raw_num = m.group('num')
        amount = 1 if raw_num is None else parse_amount(raw_num)
        if amount is None:
            return None
        unit = m.group('unit').lower()
        if unit.startswith(('минут', 'мин')):
            return now + timedelta(minutes=amount)
        if unit.startswith('час'):
            return now + timedelta(hours=amount)
        if unit.startswith('недел'):
            return now + timedelta(weeks=amount)
        if unit.startswith('месяц'):
            return now + timedelta(days=30 * amount)
        return now + timedelta(days=amount)

    found = _time(text, allow_bare_hour=False)
    hour, minute = found if found else (None, None)

    m = DATE_DOT.search(text)
    explicit_year = False
    if m:
        day, month = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else None
        if year is not None and year < 100:
            year += 2000
        explicit_year = year is not None
    else:
        m = DATE_WORD.search(text)
        if m:
            day = int(m.group(1))
            month = _month(m.group(2))
            year = int(m.group(3)) if m.group(3) else None
            explicit_year = year is not None
        else:
            day = month = year = None

    if day is not None and month is not None and 1 <= day <= 31 and 1 <= month <= 12:
        hh, mm = _time(text, allow_bare_hour=True) or (DEFAULT_HOUR, DEFAULT_MINUTE)
        try:
            target = datetime(year or now.year, month, day, hh, mm, tzinfo=tz)
        except ValueError:
            return None
        if year is None and target <= now:
            target = _safe_year(target, 1)
        if target <= now:
            return None
        return target

    m = RELATIVE_DAY.search(text)
    if m:
        day_word = m.group(1).lower()
        hh, mm = _time(text, allow_bare_hour=True) or (DEFAULT_HOUR, DEFAULT_MINUTE)
        shift = {'сегодня': 0, 'завтра': 1, 'послезавтра': 2}[day_word]
        target = _at((now + timedelta(days=shift)).date(), hh, mm, tz)
        if target <= now:
            target = _at((now + timedelta(days=1)).date(), hh, mm, tz)
        return target

    m = WEEKDAY.search(text)
    if m:
        hh, mm = _time(text, allow_bare_hour=True) or (DEFAULT_HOUR, DEFAULT_MINUTE)
        return _at(_next_weekday(now, _weekday(m.group(1))).date(), hh, mm, tz)

    if hour is not None:
        target = _at(now.date(), hour, minute, tz)
        if target <= now:
            target = _at((now + timedelta(days=1)).date(), hour, minute, tz)
        return target
    return None


def presets(now: datetime) -> list[tuple[str, str, datetime]]:
    tomorrow = (now + timedelta(days=1)).date()
    monday = _next_weekday(now, 0).date()
    return [
        ('p1h', 'Через час', now + timedelta(hours=1)),
        ('tm9', 'Завтра 9:00', _at(tomorrow, DEFAULT_HOUR, DEFAULT_MINUTE, now.tzinfo)),
        ('p3d', 'Через 3 дня', now + timedelta(days=3)),
        ('mon', 'В понедельник', _at(monday, DEFAULT_HOUR, DEFAULT_MINUTE, now.tzinfo)),
    ]
