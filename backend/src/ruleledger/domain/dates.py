"""Deterministic resolution of when a stated change takes effect.

The model only copies the words that say when ("from Monday", "w.e.f. 1st April", "agle mahine se");
this module turns them into a date against the moment the message was sent, in the workspace's time
zone. Every result carries a basis the approver sees:

  stated      an explicit calendar date was written
  resolved    a relative phrase with one sensible reading
  ambiguous   a reading was chosen, but the words allow another; the approver must confirm
  unresolved  no date could be read; the approver must enter one

Nothing here guesses silently: a phrase it does not understand is unresolved, never "today".
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIME_ZONE = 'Asia/Kolkata'
BASES = ('stated', 'resolved', 'ambiguous', 'unresolved')
MAX_PHRASE = 200

_WEEKDAYS = {name: i for i, names in enumerate((
    ('monday', 'mon'), ('tuesday', 'tue', 'tues'), ('wednesday', 'wed'), ('thursday', 'thu', 'thur', 'thurs'),
    ('friday', 'fri'), ('saturday', 'sat'), ('sunday', 'sun'))) for name in names}
_MONTHS = {name: i for i, names in enumerate((
    ('january', 'jan'), ('february', 'feb'), ('march', 'mar'), ('april', 'apr'), ('may',), ('june', 'jun'),
    ('july', 'jul'), ('august', 'aug'), ('september', 'sep', 'sept'), ('october', 'oct'), ('november', 'nov'),
    ('december', 'dec')), 1) for name in names}
_MONTH = '|'.join(sorted(_MONTHS, key=len, reverse=True))
_WEEKDAY = '|'.join(sorted(_WEEKDAYS, key=len, reverse=True))
_ORD = r'(\d{1,2})(?:st|nd|rd|th)?'

# Leading and trailing words that only say "starting at": English, Indian business English, Hinglish.
_LEAD = re.compile(r'^(?:(?:with effect from|w\.?\s?e\.?\s?f\.?|effective(?: from)?|starting(?: from)?|start(?:ing)? from|'
                   r'from|beginning(?: from)?|as of|as from|applicable from|valid from|on)\s+)+')
_TRAIL = re.compile(r'\s+(?:se|onwards?|on wards|and onwards|ke baad se)$')  # never "tak": that means until


@dataclass(frozen=True, slots=True)
class EffectiveDate:
    date: date | None
    basis: str
    note: str | None = None


def time_zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TIME_ZONE)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError('Unknown time zone') from None


def _clean(phrase: str) -> str:
    text = re.sub(r'[‘’“”"\'(),;:!?]', ' ', phrase.lower())
    text = re.sub(r'\s+', ' ', text).strip(' .-')
    for _ in range(3):
        text = _TRAIL.sub('', _LEAD.sub('', text)).strip(' .-')
    return text


def _next_weekday(today: date, weekday: int) -> date:
    return today + timedelta(days=(weekday - today.weekday() - 1) % 7 + 1)  # strictly after today


def _month_start(year: int, month: int) -> date:
    return date(year + (month - 1) // 12, (month - 1) % 12 + 1, 1)


def _valid(year: int, month: int, day: int) -> date | None:
    if 1 <= month <= 12 and 1 <= day <= monthrange(year, month)[1]:
        return date(year, month, day)
    return None


def _nearest_year(today: date, month: int, day: int) -> date | None:
    """A day and month without a year: the occurrence closest to the message (changes can be backdated)."""
    options = [d for y in (today.year - 1, today.year, today.year + 1) if (d := _valid(y, month, day))]
    return min(options, key=lambda d: (abs((d - today).days), d < today)) if options else None


def _year(text: str) -> int:
    value = int(text)
    return value + 2000 if value < 100 else value


def _fiscal_year_start(text: str, today: date) -> EffectiveDate | None:
    """Indian financial year starts 1 April. FY27, FY 2026-27 and FY2026-27 all start on 1 April 2026."""
    if m := re.fullmatch(r'(?:fy|financial year|f\.y\.)\s?(\d{2,4})(?:\s?[-/]\s?(\d{2,4}))?', text):
        first, second = m.group(1), m.group(2)
        if second is not None:
            start = _year(first)
        else:
            start = _year(first) - 1  # FY27 names the year it ends in
        return EffectiveDate(date(start, 4, 1), 'resolved', f'start of financial year {start}-{str(start + 1)[2:]}')
    if text in ('next financial year', 'next fy', 'new financial year', 'the new financial year', 'agle financial year', 'new fy',
                'the new fy', 'next f y', 'naya financial year', 'agle fy', 'coming fy', 'the coming financial year'):
        year = today.year if today < date(today.year, 4, 1) else today.year + 1
        return EffectiveDate(date(year, 4, 1), 'resolved', 'start of the next financial year')
    return None


def resolve(phrase: str | None, reference: datetime, zone: ZoneInfo) -> EffectiveDate:
    """Resolve the words that say when, against the moment they were written."""
    if not phrase or not isinstance(phrase, str) or len(phrase) > MAX_PHRASE:
        return EffectiveDate(None, 'unresolved')
    if reference.tzinfo is None:
        raise ValueError('Reference time must be timezone-aware')
    today = reference.astimezone(zone).date()
    text = _clean(phrase)
    if not text:
        return EffectiveDate(None, 'unresolved')

    if text in ('immediately', 'immediate effect', 'immediate', 'right away', 'now', 'today', 'aaj', 'abhi',
                'this moment', 'effective immediately', 'with immediate effect', 'turant', 'abhi se', 'aaj se', 'ab', 'ab se',
                'is waqt se', 'right now'):
        return EffectiveDate(today, 'resolved', 'the day the message was sent')
    if text in ('tomorrow', 'kal', 'tmrw', 'tmr'):
        note = 'the day after the message'
        # "kal" alone means yesterday or tomorrow; only "kal se" (from kal) is unambiguous, and _clean removed "se".
        basis = 'resolved' if text != 'kal' or re.search(r'\bse\b', phrase.lower()) else 'ambiguous'
        return EffectiveDate(today + timedelta(days=1), basis, note)

    if text in ('day after tomorrow', 'parso', 'parson'):
        # Like "kal", "parso" alone can mean two days back or ahead; with "se" (from) it can only be ahead.
        basis = 'resolved' if text == 'day after tomorrow' or re.search(r'\bse\b', phrase.lower()) else 'ambiguous'
        return EffectiveDate(today + timedelta(days=2), basis, 'two days after the message')

    if m := re.fullmatch(rf'(this |coming |next |agle |is )?({_WEEKDAY})', text):
        prefix, day = (m.group(1) or '').strip(), _WEEKDAYS[m.group(2)]
        resolved = _next_weekday(today, day)
        weekday_name = resolved.strftime('%A')
        if prefix in ('next', 'agle'):
            return EffectiveDate(resolved, 'ambiguous', f'read as the coming {weekday_name}; "next" can mean the week after')
        if today.weekday() == day:
            return EffectiveDate(resolved, 'ambiguous', f'sent on a {weekday_name}; read as the following {weekday_name}, not today')
        return EffectiveDate(resolved, 'resolved', f'the first {weekday_name} after the message')

    if text in ('next week', 'agle hafte', 'agle week', 'coming week'):
        return EffectiveDate(_next_weekday(today, 0), 'resolved', 'Monday of the following week')
    if text in ('next month', 'agle mahine', 'agle month', 'coming month', 'new month', 'the new month'):
        return EffectiveDate(_month_start(today.year, today.month + 1), 'resolved', 'first day of the following month')
    if text in ('next quarter', 'agle quarter', 'coming quarter', 'new quarter', 'the new quarter'):
        first = ((today.month - 1) // 3 + 1) * 3 + 1
        return EffectiveDate(_month_start(today.year, first), 'resolved', 'first day of the following quarter')
    if text in ('month end', 'month-end', 'the month end', 'end of the month', 'end of month', 'month close', 'the month close'):
        last = date(today.year, today.month, monthrange(today.year, today.month)[1])
        return EffectiveDate(last, 'ambiguous', 'read as the last day of this month; may mean the period after the close')
    if fiscal := _fiscal_year_start(text, today):
        return fiscal

    # 15/03/2026, 15-03-26, 15.03.2026: Indian day/month order.
    if m := re.fullmatch(r'(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})', text):
        day, month, year = int(m.group(1)), int(m.group(2)), _year(m.group(3))
        value = _valid(year, month, day)
        if value is None:
            return EffectiveDate(None, 'unresolved')
        if day <= 12 and month <= 12 and day != month:
            return EffectiveDate(value, 'ambiguous', 'read as day/month/year')
        return EffectiveDate(value, 'stated')
    if m := re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})', text):
        value = _valid(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return EffectiveDate(value, 'stated') if value else EffectiveDate(None, 'unresolved')
    # 15 March 2026, 15th March, 15th of March, March 15, March 15th 2026
    m = (re.fullmatch(rf'(?:the )?{_ORD}(?: of)? ({_MONTH})(?: (\d{{2,4}}))?', text)
         or re.fullmatch(rf'({_MONTH}) {_ORD}(?: (\d{{2,4}}))?', text))
    if m:
        groups = m.groups()
        if groups[0].isdigit():
            day, month = int(groups[0]), _MONTHS[groups[1]]
        else:
            month, day = _MONTHS[groups[0]], int(groups[1])
        if groups[2]:
            value = _valid(_year(groups[2]), month, day)
            return EffectiveDate(value, 'stated') if value else EffectiveDate(None, 'unresolved')
        value = _nearest_year(today, month, day)
        return EffectiveDate(value, 'resolved', 'year taken as the nearest to the message') if value else EffectiveDate(None, 'unresolved')
    # 1st, the 1st, 1 tarikh, 1st of next month, 1st of the month
    if m := re.fullmatch(rf'(?:the )?{_ORD}(?: tarikh| tareekh| date)?( of next month| of the month| of this month| agle mahine)?', text):
        day, which = int(m.group(1)), (m.group(2) or '').strip()
        if which in ('of next month', 'agle mahine'):
            start = _month_start(today.year, today.month + 1)
            value = _valid(start.year, start.month, day)
            return EffectiveDate(value, 'resolved', 'that day of the following month') if value else EffectiveDate(None, 'unresolved')
        this_month = _valid(today.year, today.month, day)
        if this_month is not None and this_month > today:
            return EffectiveDate(this_month, 'resolved', 'that day of this month')
        start = _month_start(today.year, today.month + 1)
        value = _valid(start.year, start.month, day)
        if value is None:
            return EffectiveDate(None, 'unresolved')
        basis = 'ambiguous' if this_month == today else 'resolved'
        return EffectiveDate(value, basis, 'that day of the following month')
    # April, from April 2026, next April
    if m := re.fullmatch(rf'(next |agle |this |coming )?({_MONTH})(?: (\d{{4}}))?', text):
        month = _MONTHS[m.group(2)]
        if m.group(3):
            return EffectiveDate(date(int(m.group(3)), month, 1), 'stated')
        year = today.year if month > today.month else today.year + 1
        if month == today.month:
            return EffectiveDate(date(today.year + 1, month, 1), 'ambiguous',
                                 'this month already started; read as the same month next year')
        return EffectiveDate(date(year, month, 1), 'resolved', 'first day of that month')
    return EffectiveDate(None, 'unresolved')


def explicit(hint: date | None) -> EffectiveDate:
    return EffectiveDate(hint, 'stated') if hint is not None else EffectiveDate(None, 'unresolved')


# ------------------------------------------------------------------ when the words were written

def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def chat_sent_at(locator: str) -> datetime | None:
    """Chat locators are message:<id>@<createdDateTime>[:reply-to:<id>]."""
    if not locator.startswith('message:') or '@' not in locator:
        return None
    stamp = locator.split(':reply-to:', 1)[0].split('@', 1)[1]
    try:
        return _aware(datetime.fromisoformat(stamp.replace('Z', '+00:00')))
    except ValueError:
        return None


def email_sent_at(header_content: str) -> datetime | None:
    """The parsed 'Date: ...' header block of an email."""
    if not header_content.lower().startswith('date:'):
        return None
    try:
        return _aware(parsedate_to_datetime(header_content.split(':', 1)[1].strip()))
    except (TypeError, ValueError, IndexError):
        return None


def day_label(value) -> str:
    """A day as people write it in messages and cards: '1 May 2026'. Accepts a date, a datetime or an ISO string."""
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value[:10])
        except ValueError:
            return value[:10]
    if not isinstance(value, date):
        return ''
    return f'{value.day} {value.strftime("%b %Y")}'
