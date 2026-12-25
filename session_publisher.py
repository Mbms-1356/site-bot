import base64
import html
import json
import os
import time as clock
from datetime import datetime, timedelta, timezone, time
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import requests

TEHRAN = ZoneInfo('Asia/Tehran')
CHANNEL = '@forexin_turkaslanifree'
REPO = os.environ.get('GH_REPO', 'Mbms-1356/site-bot')
GH_PAT = (os.environ.get('GH_PAT') or os.environ.get('GH_TOKEN') or '').strip()
TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()
STATE_PATH = Path('session_state.json')
CONTENT_PATH = Path('content/session_messages.json')
DAILY_PATH = Path('content/daily_messages.json')
NEWS_URL = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'

try:
    SESSION_GRACE_MINUTES = max(
        1, min(int(os.environ.get('SESSION_GRACE_MINUTES', os.environ.get('SESSION_CATCHUP_MINUTES', '5'))), 15)
    )
except ValueError:
    SESSION_GRACE_MINUTES = 5
try:
    CALENDAR_GRACE_MINUTES = max(10, min(int(os.environ.get('CALENDAR_GRACE_MINUTES', '60')), 180))
except ValueError:
    CALENDAR_GRACE_MINUTES = 60

CARD_PATHS = {
    'frankfurt_open': Path('assets/session_frankfurt.png'),
    'london_open': Path('assets/session_london.png'),
    'newyork_open': Path('assets/session_newyork.png'),
    'newyork_stocks_open': Path('assets/session_nyse.png'),
    'london_close': Path('assets/session_london_close.png'),
}

EVENTS = [
    ('frankfurt_open', '🇩🇪 بازشدن فرانکفورت', 'Europe/Berlin', 8, 0),
    ('london_open', '🇬🇧 بازشدن لندن', 'Europe/London', 8, 0),
    ('newyork_open', '🇺🇸 بازشدن نیویورک و شروع هم‌پوشانی لندن–نیویورک', 'America/New_York', 8, 0),
    ('newyork_stocks_open', '📈 بازشدن بورس نیویورک (NYSE/Nasdaq)', 'America/New_York', 9, 30),
    ('london_close', '🇬🇧 بسته‌شدن لندن', 'Europe/London', 17, 0),
]
EVENT_MARKETS = {
    'frankfurt_open': 'XETR',
    'london_open': 'XLON',
    'newyork_open': 'XNYS',
    'newyork_stocks_open': 'XNYS',
    'london_close': 'XLON',
}
EVENT_ZONES = {key: zone for key, _, zone, _, _ in EVENTS}
TARGET_MARKETS = ('XETR', 'XLON', 'XNYS')
_SESSION_CACHE = {}
_NEWS_CACHE = {'date': None, 'fetched_at': 0.0, 'attempted_at': 0.0, 'rows': None}


@lru_cache(maxsize=None)
def _calendar(name, year):
    return xcals.get_calendar(name, start=f'{year - 1}-01-01', end=f'{year + 2}-12-31')


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return default


def event_instances(now):
    """Yield each nearby event in Tehran time; event zones retain local DST rules."""
    now = now.astimezone(TEHRAN)
    for delta in (-1, 0, 1):
        date = (now + timedelta(days=delta)).date()
        for key, label, zone, hour, minute in EVENTS:
            local = datetime.combine(date, time(hour, minute), tzinfo=ZoneInfo(zone))
            yield key, label, local.astimezone(TEHRAN)


def is_market_session(market, session_date):
    """Fail closed: calendar errors suppress notices rather than risk holiday spam."""
    key = (market, session_date.isoformat())
    if key in _SESSION_CACHE:
        return _SESSION_CACHE[key]
    try:
        opened = bool(_calendar(market, session_date.year).is_session(session_date.isoformat()))
    except Exception as exc:
        print(f'market calendar unavailable for {market}; suppressing notice ({type(exc).__name__})')
        opened = False
    _SESSION_CACHE[key] = opened
    return opened


def any_market_open(session_date):
    return any(is_market_session(market, session_date) for market in TARGET_MARKETS)


def event_market_open(key, event_time):
    market = EVENT_MARKETS.get(key)
    zone = EVENT_ZONES.get(key)
    if not market or not zone:
        return False
    local_date = event_time.astimezone(ZoneInfo(zone)).date()
    return is_market_session(market, local_date)


def send_message(text):
    try:
        response = requests.post(
            f'https://api.telegram.org/bot{TOKEN}/sendMessage',
            json={
                'chat_id': CHANNEL,
                'text': text,
                'parse_mode': 'HTML',
                'disable_web_page_preview': True,
            },
            timeout=20,
        )
        response.raise_for_status()
        data = response.json()
        if not data.get('ok'):
            raise RuntimeError('Telegram rejected the message')
    except Exception as exc:
        # The token is part of Telegram's URL; never propagate the raw request error.
        raise RuntimeError(f'Telegram sendMessage failed ({type(exc).__name__})') from None


def send_event_card(key, caption):
    """Send a branded session card, falling back to text if the asset is unavailable."""
    card = CARD_PATHS.get(key)
    if not card or not card.exists():
        send_message(caption)
        return
    try:
        with card.open('rb') as _raw_image:
            _image_bytes = _raw_image.read()
        try:
            import brand_logo as _brand
            _image_bytes = _brand.overlay_on_image(
                _image_bytes, corner='top-left', fraction=0.16)
        except Exception:
            pass
        import io as _io
        with _io.BytesIO(_image_bytes) as image:
            response = requests.post(
                f'https://api.telegram.org/bot{TOKEN}/sendPhoto',
                data={
                    'chat_id': CHANNEL,
                    'caption': caption[:1024],
                    'parse_mode': 'HTML',
                },
                files={'photo': (card.name, image, 'image/png')},
                timeout=30,
            )
        response.raise_for_status()
        data = response.json()
        if not data.get('ok'):
            raise RuntimeError('Telegram rejected the session card')
    except Exception as exc:
        raise RuntimeError(f'Telegram sendPhoto failed ({type(exc).__name__})') from None


def _publish_once(event_id, title, state, now, send):
    """Persist a delivery intent before Telegram; ambiguous outcomes are not replayed."""
    if event_id in state:
        return False
    state[event_id] = {
        'status': 'intent',
        'intent_at': now.isoformat(),
        'title': title,
    }
    # If this checkpoint fails, no Telegram side effect has happened.
    save_state(state)
    try:
        send()
    except Exception:
        state[event_id]['status'] = 'unknown'
        state[event_id]['updated_at'] = now.isoformat()
        try:
            save_state(state)
        except Exception:
            # The durable pre-send intent still blocks an automatic replay.
            pass
        raise
    state[event_id] = {
        'status': 'sent',
        'published_at': now.isoformat(),
        'title': title,
    }
    # If this checkpoint fails, the remote pre-send intent remains durable.
    save_state(state)
    return True


def _fetch_news_rows(now):
    current = clock.monotonic()
    if (
        _NEWS_CACHE['date'] == now.date()
        and _NEWS_CACHE['rows'] is not None
        and current - _NEWS_CACHE['fetched_at'] < 60
    ):
        return _NEWS_CACHE['rows']
    if (
        _NEWS_CACHE.get('date') == now.date()
        and _NEWS_CACHE.get('rows') is None
        and current - _NEWS_CACHE.get('attempted_at', 0.0) < 60
    ):
        raise RuntimeError('economic calendar retry throttled')
    _NEWS_CACHE.update(date=now.date(), attempted_at=current, rows=None)
    response = requests.get(NEWS_URL, headers={'User-Agent': 'forexin-session-publisher'}, timeout=15)
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise ValueError('economic calendar response is not a list')
    _NEWS_CACHE.update(date=now.date(), fetched_at=clock.monotonic(), rows=rows)
    return rows


def publish_economic_calendar(now, state):
    """Publish today's High/Medium economic calendar once, with a recovery window."""
    scheduled = now.replace(hour=8, minute=0, second=0, microsecond=0)
    age = (now - scheduled).total_seconds()
    event_id = f'news:{now.date().isoformat()}'
    if age < 0 or age > CALENDAR_GRACE_MINUTES * 60 or event_id in state:
        return False
    try:
        rows = _fetch_news_rows(now)
    except Exception as exc:
        if str(exc) != 'economic calendar retry throttled':
            print(f'economic calendar fetch failed ({type(exc).__name__}); will retry')
        return False

    events = []
    for item in rows:
        if str(item.get('impact', '')).strip().casefold() not in {'high', 'medium'}:
            continue
        try:
            event_time = datetime.fromisoformat(str(item['date']).replace('Z', '+00:00'))
            if event_time.tzinfo is None:
                event_time = event_time.replace(tzinfo=timezone.utc)
            event_time = event_time.astimezone(TEHRAN)
        except Exception:
            continue
        if event_time.date() != now.date():
            continue
        country = html.escape(str(item.get('country') or '🌐'))
        title = html.escape(str(item.get('title') or 'رویداد اقتصادی'))
        impact = 'زیاد' if str(item.get('impact', '')).strip().casefold() == 'high' else 'متوسط'
        events.append((event_time, f'• {country} | <b>{title}</b> — {event_time:%H:%M} تهران ({impact})'))

    lines = [line for _, line in sorted(events, key=lambda row: row[0])[:12]]
    if lines:
        message = (
            '📰 <b>تقویم اقتصادی امروز</b>\n\n' + '\n'.join(lines) +
            '\n\n🕒 زمان همه رویدادها به وقت تهران است.\n'
            '⚠️ این فهرست اطلاع‌رسانی آموزشی است و سیگنال خرید یا فروش نیست.'
        )
    else:
        message = (
            '📰 <b>تقویم اقتصادی امروز</b>\n\n'
            'برای امروز رویداد اقتصادی با اثر متوسط یا زیاد در تقویم ثبت نشده است.\n\n'
            '⚠️ این پیام اطلاع‌رسانی آموزشی است و سیگنال خرید یا فروش نیست.'
        )
    return _publish_once(event_id, 'تقویم اقتصادی امروز', state, now, lambda: send_message(message))


def publish_daily_message(now, state):
    """Publish one reviewed daily affirmation and one educational maxim."""
    messages = load_json(DAILY_PATH, {})
    affirmations = messages.get('affirmations') or []
    wisdom = messages.get('wisdom') or []
    if not affirmations or not wisdom:
        return False
    scheduled = now.replace(hour=9, minute=0, second=0, microsecond=0)
    age = (now - scheduled).total_seconds()
    event_id = f'daily-message:{now.date().isoformat()}'
    if age < 0 or age > 20 * 60 or event_id in state:
        return False
    index = now.timetuple().tm_yday - 1
    affirmation = affirmations[index % len(affirmations)]
    maxim = wisdom[index % len(wisdom)]
    message = (
        '🌟 <b>پیام آموزشی روز Forexin</b>\n\n'
        f'🧠 <b>جمله تأکیدی:</b>\n{affirmation}\n\n'
        f'📚 <b>حکمت آموزشی:</b>\n{maxim}\n\n'
        '⚠️ این پیام تألیفی و آموزشی است؛ توصیه خرید یا فروش و وعده سود نیست.'
    )
    return _publish_once(event_id, 'پیام آموزشی روز', state, now, lambda: send_message(message))


def save_state(state):
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if not GH_PAT:
        raise RuntimeError('GH_PAT is required to persist session state')
    url = f'https://api.github.com/repos/{REPO}/contents/session_state.json'
    headers = {
        'Authorization': f'Bearer {GH_PAT}',
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'forexin-session-publisher',
    }
    old = requests.get(url, headers=headers, timeout=15)
    payload = {
        'message': 'Record published market session event',
        'content': base64.b64encode(STATE_PATH.read_bytes()).decode(),
    }
    if old.ok:
        payload['sha'] = old.json().get('sha')
    response = requests.put(url, headers=headers, json=payload, timeout=20)
    response.raise_for_status()


def run_once(now=None):
    """Check the current schedule once; safe to call from a short-interval worker."""
    if not TOKEN:
        raise RuntimeError('TELEGRAM_BOT_TOKEN is missing')
    if now is None:
        now = datetime.now(TEHRAN)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=TEHRAN)
    else:
        now = now.astimezone(TEHRAN)

    content = load_json(CONTENT_PATH, {})
    state = load_json(STATE_PATH, {})
    if not isinstance(content, dict):
        content = {}
    if not isinstance(state, dict):
        state = {}

    # Do not send calendar, daily, or session notices on a full holiday/weekend.
    if not any_market_open(now.date()):
        return []

    published = []
    if publish_daily_message(now, state):
        published.append(f'daily-message:{now.date().isoformat()}')
    if publish_economic_calendar(now, state):
        published.append(f'news:{now.date().isoformat()}')

    for key, label, event_time in event_instances(now):
        age = (now - event_time).total_seconds()
        event_id = f'{key}:{event_time.date().isoformat()}'
        if age < 0 or age > SESSION_GRACE_MINUTES * 60 or event_id in state:
            continue
        if not event_market_open(key, event_time):
            continue
        item = content.get(key)
        if not item:
            continue
        text = item['body'] + f'\n\n🕒 زمان رویداد: {event_time.strftime("%Y-%m-%d %H:%M")} به وقت ایران'
        if _publish_once(event_id, item.get('title', label), state, now,
                         lambda: send_event_card(key, text)):
            published.append(event_id)

    return published


def main():
    published = run_once()
    if published:
        print('published:', ', '.join(published))


if __name__ == '__main__':
    main()
