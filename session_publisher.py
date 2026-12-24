import base64
import json
import os
from datetime import datetime, timedelta, timezone, time
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

TEHRAN = ZoneInfo('Asia/Tehran')
CHANNEL = '@forexin_turkaslanifree'
REPO = os.environ.get('GH_REPO', 'Mbms-1356/site-bot')
GH_PAT = os.environ.get('GH_PAT', '').strip()
TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '').strip()
STATE_PATH = Path('session_state.json')
CONTENT_PATH = Path('content/session_messages.json')
DAILY_PATH = Path('content/daily_messages.json')
NEWS_URL = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'
try:
    SESSION_CATCHUP_MINUTES = max(20, min(int(os.environ.get('SESSION_CATCHUP_MINUTES', '360')), 720))
except ValueError:
    SESSION_CATCHUP_MINUTES = 360
CARD_PATHS = {
    'london_open': Path('assets/session_london.png'),
    'newyork_open': Path('assets/session_newyork.png'),
    'newyork_stocks_open': Path('assets/session_nyse.png'),
}

EVENTS = [
    ('frankfurt_open', '🇩🇪 بازشدن فرانکفورت', 'Europe/Berlin', 8, 0),
    ('london_open', '🇬🇧 بازشدن لندن', 'Europe/London', 8, 0),
    ('newyork_open', '🇺🇸 بازشدن نیویورک و شروع هم‌پوشانی لندن–نیویورک', 'America/New_York', 8, 0),
    ('newyork_stocks_open', '📈 بازشدن بورس نیویورک (NYSE/Nasdaq)', 'America/New_York', 9, 30),
    ('london_close', '🇬🇧 بسته‌شدن لندن', 'Europe/London', 17, 0),
]


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return default


def event_instances(now):
    for delta in (-1, 0, 1):
        date = (now + timedelta(days=delta)).date()
        for key, label, zone, hour, minute in EVENTS:
            local = datetime.combine(date, time(hour, minute), tzinfo=ZoneInfo(zone))
            yield key, label, local.astimezone(TEHRAN)


def send_message(text):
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


def send_event_card(key, caption):
    """Send a branded session card, falling back to text if the asset is unavailable."""
    card = CARD_PATHS.get(key)
    if not card or not card.exists():
        send_message(caption)
        return
    with card.open('rb') as image:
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


def publish_high_impact_news(now, state):
    """Publish today's high-impact calendar items once, within the 08:00 window."""
    scheduled = now.replace(hour=8, minute=0, second=0, microsecond=0)
    age = (now - scheduled).total_seconds()
    event_id = f'news:{now.date().isoformat()}'
    if age < 0 or age > 20 * 60 or event_id in state:
        return False
    try:
        response = requests.get(NEWS_URL, headers={'User-Agent': 'forexin-session-publisher'}, timeout=15)
        response.raise_for_status()
        rows = response.json()
    except Exception:
        return False
    lines = []
    for item in rows:
        if item.get('impact') != 'High':
            continue
        try:
            event_time = datetime.fromisoformat(str(item['date']).replace('Z', '+00:00')).astimezone(TEHRAN)
        except Exception:
            continue
        if event_time.date() != now.date():
            continue
        lines.append(f"• {item.get('country', '🌐')} | <b>{item.get('title', 'خبر پرقدرت')}</b> — {event_time:%H:%M}")
        if len(lines) >= 8:
            break
    if not lines:
        return False
    message = (
        '📰 <b>اخبار مهم امروز</b>\n\n' + '\n'.join(lines) +
        '\n\n🕒 همه زمان‌ها به وقت تهران هستند.\n'
        '⚠️ خبر مهم می‌تواند نوسان ایجاد کند؛ این پیام آموزشی است و سیگنال خرید یا فروش نیست.'
    )
    return _publish_once(event_id, 'اخبار مهم اقتصادی', state, now,
                         lambda: send_message(message))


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
    return _publish_once(event_id, 'پیام آموزشی روز', state, now,
                         lambda: send_message(message))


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


def main():
    if not TOKEN:
        raise RuntimeError('TELEGRAM_BOT_TOKEN is missing')
    content = load_json(CONTENT_PATH, {})
    state = load_json(STATE_PATH, {})
    now = datetime.now(TEHRAN)
    published = []
    if publish_daily_message(now, state):
        published.append(f'daily-message:{now.date().isoformat()}')
    # Forex session notifications are paused on Saturday and Sunday.
    if now.weekday() >= 5:
        if published:
            print('published:', ', '.join(published))
        else:
            print('weekend: session publishing paused')
        return
    if publish_high_impact_news(now, state):
        published.append(f'news:{now.date().isoformat()}')
    # GitHub Actions schedules can be delayed by hours. Catch up for at most
    # six hours, label late posts, and deduplicate by local event date.
    for key, label, event_time in event_instances(now):
        age = (now - event_time).total_seconds()
        event_id = f'{key}:{event_time.date().isoformat()}'
        if age < 0 or age > SESSION_CATCHUP_MINUTES * 60 or event_id in state:
            continue
        item = content.get(key)
        if not item:
            continue
        text = item['body'] + f'\n\n🕒 زمان رویداد: {event_time.strftime("%Y-%m-%d %H:%M")} به وقت ایران'
        if age > 20 * 60:
            delay_minutes = int(age // 60)
            text += f'\n\n⚠️ این اطلاع‌رسانی با حدود {delay_minutes} دقیقه تأخیر ارسال شده است.'
        if _publish_once(event_id, item.get('title', label), state, now,
                         lambda: send_event_card(key, text)):
            published.append(event_id)
    if published:
        print('published:', ', '.join(published))
    else:
        print('no session event due')


if __name__ == '__main__':
    main()
