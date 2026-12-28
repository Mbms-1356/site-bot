import base64, html, io, json, os, re, subprocess, tempfile, threading, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from content_package import make_package, score_package
from content_control import draft_path, load_index, quality_gate_passed, save_package, set_status, summary
from file_intake import classify, extract_text, ocr_image
from private_intake import RetryableIntakeError, process_private_upload
import private_intake_queue
from quality_gate import verify_image_bytes, verify_video_bytes
from publishing_orchestrator import build_publish_queue
from visual_asset_agent import build_asset_jobs
from analytics_agent import build_report as build_analytics_report
from github_app_auth import readiness as github_app_readiness, github_token
from reel_renderer import render_cover_image, render_image_reel
from brand_config import brand_links
from health_check import run_checks, format_report
from content_panel import (MAIN_MENU, INTAKE_MENU, QUALITY_MENU, OPERATIONS_MENU,
                          CONTROL_MENU, COMMANDS_MENU, dashboard_text, BUTTON_GUIDE, HELP_TEXT)
from platform_adapters import platform_status_text

TOKEN = os.environ.get('TOKEN_CONTENT_AGENT', '').strip()
PAT = github_token()
STAGING_PAT = os.environ.get('GH_STAGING_PAT', '').strip()
GROQ = os.environ.get('GROQ_KEY', '').strip()
OPENROUTER = os.environ.get('OPENROUTER_KEY', '').strip()
# Free-only mode (default ON): the bot must not depend on paid APIs.
# Text uses OpenRouter ":free" models first, then the free Groq tier, then a
# local extractive fallback. Vision uses free OpenRouter vision models.
# Speech stays on free edge-tts. Set CONTENT_FREE_ONLY=0 only if the owner
# explicitly wants a paid model again.
FREE_ONLY = os.environ.get('CONTENT_FREE_ONLY', '1').strip() not in ('0', 'false', 'False')
FREE_TEXT_MODELS = ('qwen/qwen3-next-80b-a3b-instruct:free', 'meta-llama/llama-3.3-70b-instruct:free',
                    'deepseek/deepseek-chat-v3-0324:free', 'google/gemma-3-27b-it:free',
                    'mistralai/mistral-small-3.2-24b-instruct:free')
FREE_VISION_MODELS = ('meta-llama/llama-3.2-11b-vision-instruct:free', 'google/gemma-3-4b-it:free',
                      'qwen/qwen2.5-vl-7b-instruct:free')
PAID_TEXT_MODEL = 'openai/gpt-4o-mini'
PAID_VISION_MODEL = 'openai/gpt-4o-mini'
CONTENT_ADMIN_CHAT_ID = os.environ.get('CONTENT_ADMIN_CHAT_ID', '').strip()
try:
    _admin_file_id = str(json.loads(Path('admin.json').read_text()).get('id', '')).strip()
except Exception:
    _admin_file_id = ''
if _admin_file_id:
    CONTENT_ADMIN_CHAT_ID = _admin_file_id
SITE_REPO = 'Mbms-1356/forexin-site-'
EXPECTED_DRAFT_REPO = 'Mbms-1356/mahdi-'
DRAFT_REPO = os.environ.get('CONTENT_STAGING_REPO', EXPECTED_DRAFT_REPO).strip()
PUBLISH_CHANNEL_ID = os.environ.get('CONTENT_PUBLISH_CHANNEL', '@forexin_turkaslanifree').strip()
SELF_REPO = os.environ.get('GITHUB_REPOSITORY', 'Mbms-1356/site-bot')
MANUAL_DELIVERY_ONLY = os.environ.get('CONTENT_MANUAL_DELIVERY_ONLY', '1').strip() not in ('0', 'false', 'False')
BASE_NAMES = {'forexin_turkaslani_base', 'forexinturkaslanibase'}
STATE_PATH = 'content-agent-state.json'
API = 'https://api.telegram.org/bot' + TOKEN
PRIVATE_QUEUE_WRITE_LOCK = threading.RLock()
PRIVATE_QUEUE_WORKER_LOCK = threading.Lock()
PRIVATE_QUEUE_WAKE = threading.Event()
PRIVATE_QUEUE_WORKER_DONE = threading.Event()
PRIVATE_QUEUE_WORKER_DONE.set()
PRIVATE_QUEUE_STOP = threading.Event()


def http(url, data=None, headers=None, timeout=60, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    return urllib.request.urlopen(req, timeout=timeout).read()


def tg(method, params=None):
    q = '' if not params else '?' + urllib.parse.urlencode(params)
    last = None
    # Only read-only Telegram methods are retried automatically. Retrying a
    # send after a lost response can create duplicate public messages.
    attempts = 3 if method in {'getUpdates', 'getFile', 'getMe', 'getChatMember'} else 1
    for attempt in range(attempts):
        try:
            return json.loads(http(API + '/' + method + q, headers={'User-Agent': 'ForexinContentAgent'}, timeout=30))
        except Exception as exc:
            last = exc
            if attempt + 1 < attempts:
                time.sleep(2 ** attempt)
    raise last


def safe_error(exc):
    """Return error type/status only; exception text may contain private data."""
    label = type(exc).__name__
    status = getattr(exc, 'code', None)
    if isinstance(status, int):
        label += f' (HTTP {status})'
    return label[:80]


class TelegramNotConfiguredError(RuntimeError):
    """Telegram delivery was not attempted because its credential is absent."""


class TelegramUploadOutcomeUnknownError(RuntimeError):
    """Telegram may have accepted a media upload whose response was lost."""


def tg_send(chat_id, text, keyboard=None):
    params = {'chat_id': chat_id, 'text': text}
    if keyboard:
        params['reply_markup'] = json.dumps(keyboard, ensure_ascii=False)
    try:
        result = tg('sendMessage', params)
        if not result.get('ok'):
            print('telegram-send-result: failed', result.get('description', 'unknown'))
        return result
    except Exception as exc:
        print('telegram-send-failed:', safe_error(exc))
        return None


def tg_upload(method, field, filename, data, chat_id, caption='', keyboard=None, raise_errors=False):
    """Upload a preview binary to Telegram using multipart/form-data."""
    if not data:
        if raise_errors:
            raise ValueError('Telegram upload data is empty')
        return None
    if not TOKEN:
        if raise_errors:
            raise TelegramNotConfiguredError('Telegram bot credential is not configured')
        return None
    boundary = '----ForexinPreview' + str(int(time.time() * 1000))
    parts = []
    def text_part(name, value):
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n').encode())
    text_part('chat_id', str(chat_id))
    if caption:
        text_part('caption', caption[:1000])
    if keyboard:
        text_part('reply_markup', json.dumps(keyboard, ensure_ascii=False))
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode())
    parts.append(data)
    parts.append(f'\r\n--{boundary}--\r\n'.encode())
    try:
        result = json.loads(http(API + '/' + method, b''.join(parts), {
            'Content-Type': 'multipart/form-data; boundary=' + boundary,
            'User-Agent': 'ForexinContentAgent'}, timeout=180))
    except Exception as exc:
        print('telegram-upload-failed:', method, safe_error(exc))
        if raise_errors:
            raise TelegramUploadOutcomeUnknownError(
                'Telegram media upload outcome is unknown; manual reconciliation required') from None
        return None
    if raise_errors and isinstance(result, dict) and result.get('ok') is False:
        print('telegram-upload-failed:', method, 'explicit API rejection')
        raise RuntimeError('Telegram rejected media upload')
    if raise_errors and (not isinstance(result, dict) or result.get('ok') is not True):
        raise TelegramUploadOutcomeUnknownError(
            'Telegram media upload response was ambiguous; manual reconciliation required')
    return result


def compact_image(data, max_side=1600, quality=82):
    """Keep a readable JPEG archive copy while avoiding large Git/Drive blobs."""
    try:
        from PIL import Image
        image = Image.open(io.BytesIO(data)).convert('RGB')
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, format='JPEG', quality=quality, optimize=True, progressive=True)
        return out.getvalue()
    except Exception:
        return data


def preview_package(chat_id, package, article, audio=None, reel=None, image=None, send_assets=True,
                    source_media=None, source_name='', source_kind=''):
    """Send every generated asset to the admin before any public publication."""
    if not CONTENT_ADMIN_CHAT_ID or str(chat_id) != str(CONTENT_ADMIN_CHAT_ID):
        return
    package_id = package.get('id', '')
    keyboard = draft_keyboard(package, True)
    title = article.get('title', 'بدون عنوان')
    caption = ('🔍 پیش‌نمایش برای بررسی انسانی\n\n' + title + '\n\n' +
               str(article.get('description', '')) +
               '\n\n⚠️ ربات چیزی منتشر نمی‌کند؛ همه خروجی‌ها همین‌جا تحویل داده می‌شوند و انتشار دستی با خودتان است.')
    if image and send_assets:
        tg_upload('sendPhoto', 'photo', package.get('slug', 'cover') + '.jpg', image, chat_id, caption, keyboard)

    # Everything needed for review/copying is delivered in Telegram; GitHub is
    # only the behind-the-scenes archive and recovery store.
    def send_long(text, first_keyboard=None):
        text = str(text or '')
        if not text:
            return
        chunks = [text[i:i + 3500] for i in range(0, len(text), 3500)]
        for i, chunk in enumerate(chunks):
            tg_send(chat_id, chunk, first_keyboard if i == 0 else None)

    body = article.get('body') or []
    body_text = '\n\n'.join(
        ('• ' + str(x.get('heading', '')) + '\n' + str(x.get('content', '')))
        if isinstance(x, dict) else str(x) for x in body
    )
    short_video = package.get('short_video', {})
    platforms = package.get('platforms', {})
    lines = [
        '📰 بسته کامل آماده بررسی در تلگرام',
        '', '🆔 پیش‌نویس: ' + package_id,
        '📌 عنوان: ' + title,
        '', '📝 توضیح کوتاه:', str(article.get('description', '')),
        '', '📚 متن مقاله:', body_text or str(article.get('excerpt', '')),
        '', '🔊 متن کامل پادکست:', str(package.get('podcast', {}).get('script') or article.get('podcast_script', '')),
        '', '🎯 قلاب‌های پیشنهادی:',
    ]
    lines.extend('• ' + str(x) for x in short_video.get('hooks', []))
    lines.extend(['', '🎬 متن ریلز:', str(short_video.get('script', '')),
                  '', '📣 کپشن‌ها و خروجی پلتفرمی:'])
    labels = {'instagram': 'اینستاگرام', 'telegram': 'تلگرام', 'whatsapp': 'واتساپ',
              'tiktok': 'تیک‌تاک', 'youtube': 'یوتیوب', 'linkedin': 'لینکدین', 'x': 'ایکس'}
    for key, label in labels.items():
        item = platforms.get(key, {})
        text = item.get('caption') or item.get('text') or item.get('description') or ''
        tags = item.get('hashtags') or item.get('tags') or []
        lines.extend(['', '🔹 ' + label + ':', str(text), 'هشتگ‌ها: ' + ' '.join(map(str, tags))])
    lines.extend(['', '🔗 لینک‌های رسمی:', brand_links(),
                  '', '⚠️ ربات چیزی منتشر نمی‌کند؛ انتشار دستی با خودتان است.',
                  '✅ بررسی شد | 🚫 رد | ✏️ اصلاح دستی'])
    send_long('\n'.join(lines), keyboard)
    if audio and send_assets:
        tg_upload('sendAudio', 'audio', package.get('slug', 'podcast') + '.mp3', audio, chat_id,
                  '🔊 صوت فارسی تحویلی — ربات منتشر نمی‌کند', keyboard)
    if reel and send_assets:
        tg_upload('sendVideo', 'video', package.get('slug', 'reel') + '.mp4', reel, chat_id,
                  '🎬 ریلز ۹:۱۶ تحویلی — ربات منتشر نمی‌کند', keyboard)
    if source_media and send_assets and source_kind in ('audio', 'video', 'document'):
        suffix = Path(str(source_name or '')).suffix.lower()
        safe_name = re.sub(r'[^A-Za-z0-9._-]+', '_',
                           Path(str(source_name or 'source.bin').replace('\\', '/')).name)[:120]
        if source_kind == 'audio' and (suffix == '.ogg' or str(source_name).lower().endswith('.ogg')):
            method, field = 'sendVoice', 'voice'
        elif source_kind == 'audio':
            method, field = 'sendAudio', 'audio'
        elif source_kind == 'video':
            method, field = 'sendVideo', 'video'
        else:
            method, field = 'sendDocument', 'document'
        tg_upload(method, field, safe_name or 'source.bin', source_media, chat_id,
                  '📎 فایل ورودی تحویلی برای بازبینی — ربات منتشر نمی‌کند', keyboard,
                  raise_errors=True)


def gh_binary(path, repo=SITE_REPO, token=None):
    token = token if token is not None else (STAGING_PAT if repo == DRAFT_REPO else PAT)
    if not token:
        return None
    item = gh_json(path, repo, token)
    if not isinstance(item, dict):
        return None
    content = item.get('content')
    if content and item.get('encoding') == 'base64':
        try:
            return base64.b64decode(content, validate=False)
        except Exception:
            pass

    # The Contents API omits base64 content for larger files. Request the raw
    # representation with the same scoped credential instead of treating the
    # missing JSON field as an absent asset.
    raw_url = ('https://api.github.com/repos/' + repo + '/contents/'
               + urllib.parse.quote(str(path), safe='/'))
    headers = {'Authorization': 'Bearer ' + token,
               'Accept': 'application/vnd.github.raw',
               'User-Agent': 'ForexinContentAgent'}
    try:
        return http(raw_url, headers=headers, timeout=180)
    except Exception:
        download_url = item.get('download_url')
        try:
            parts = urllib.parse.urlsplit(str(download_url or ''))
            expected_prefix = '/' + repo + '/'
            if (parts.scheme == 'https' and parts.netloc == 'raw.githubusercontent.com'
                    and parts.path.startswith(expected_prefix)):
                return http(download_url, headers={
                    'Authorization': 'Bearer ' + token,
                    'User-Agent': 'ForexinContentAgent'}, timeout=180)
        except Exception:
            pass
    return None


PUBLIC_SITE_BASE = 'https://mbms-1356.github.io/forexin-site-/'


def _clean_public_source_url(value):
    try:
        parts = urllib.parse.urlsplit(str(value or '').strip())
    except ValueError:
        return ''
    if parts.scheme not in ('http', 'https') or not parts.netloc or parts.username or parts.password:
        return ''
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))


def _clean_public_asset_url(value, directory):
    try:
        parts = urllib.parse.urlsplit(str(value or '').strip())
    except ValueError:
        return ''
    prefix = '/forexin-site-/' + directory
    if (parts.scheme != 'https' or parts.netloc != 'mbms-1356.github.io'
            or not parts.path.startswith(prefix) or '..' in parts.path.split('/')):
        return ''
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))


def _require_human_approval(package):
    if package.get('status') != 'approved':
        raise ValueError('human approval required before publication')
    if not quality_gate_passed(package):
        raise ValueError('quality gate incomplete or blocked publication')


def _private_source_media_kind(source, path=''):
    value = str(source.get('media_type') or source.get('type') or '').lower()
    if value in ('image', 'photo', 'image-ocr', 'channel-image-ocr'):
        return 'image'
    if value in ('audio', 'voice'):
        return 'audio'
    if value in ('video', 'reel'):
        return 'video'
    suffix = Path(str(path or '')).suffix.lower()
    if suffix in ('.jpg', '.jpeg', '.png', '.webp', '.gif'):
        return 'image'
    if suffix in ('.mp3', '.m4a', '.wav', '.ogg', '.flac'):
        return 'audio'
    if suffix in ('.mp4', '.mov', '.mkv', '.webm'):
        return 'video'
    return 'document'


def _verify_private_assets(package):
    """Fetch every staged asset before approval/public writes and validate visual media."""
    source = package.setdefault('source', {})
    short_video = package.setdefault('short_video', {})
    assets = {'source_media': None, 'audio': None, 'reel': None, 'cover': None,
              'quality_changed': False}
    source_path = source.get('preview_path')
    source_kind = _private_source_media_kind(source, source_path)
    if source_path:
        source_data = gh_binary(source_path, DRAFT_REPO, STAGING_PAT)
        if not source_data:
            raise RuntimeError('private review source media is unavailable')
        assets['source_media'] = source_data
        if source_kind == 'image':
            if not verify_image_bytes(source_data):
                raise ValueError('private review image is not a valid image file')
            if source.get('review_asset_verified') is not True:
                assets['quality_changed'] = True
            source['review_asset_verified'] = True
        elif source_kind == 'video':
            technical = verify_video_bytes(source_data)
            if technical.get('valid') is not True:
                raise ValueError('private review source video failed technical validation')
            if source.get('technical_check', {}).get('valid') is not True:
                assets['quality_changed'] = True
            source['technical_check'] = {'checked': True, 'valid': True}
    elif source_kind == 'image':
        raise ValueError('private review image is missing')

    audio_path = package.get('review', {}).get('preview_audio_path', '')
    if audio_path:
        assets['audio'] = gh_binary(audio_path, DRAFT_REPO, STAGING_PAT)
        if not assets['audio']:
            raise RuntimeError('private review audio is unavailable')

    reel_path = short_video.get('preview_path', '')
    if reel_path:
        assets['reel'] = gh_binary(reel_path, DRAFT_REPO, STAGING_PAT)
        if not assets['reel']:
            raise RuntimeError('private review video is unavailable')
        technical = verify_video_bytes(assets['reel'])
        if technical.get('valid') is not True:
            raise ValueError('private review video failed technical validation')
        previous = short_video.get('technical_check') or {}
        if previous.get('checked') is not True or previous.get('valid') is not True:
            assets['quality_changed'] = True
        short_video['technical_check'] = {'checked': True, 'valid': True}

    visuals = package.setdefault('visuals', {})
    cover_path = visuals.get('cover_path')
    if cover_path:
        assets['cover'] = gh_binary(cover_path, DRAFT_REPO, STAGING_PAT)
        if not assets['cover'] or not verify_image_bytes(assets['cover']):
            raise ValueError('private review cover is missing or invalid')
        if visuals.get('cover_verified') is not True:
            assets['quality_changed'] = True
        visuals['cover_verified'] = True
    return assets


def publish_approved_package(package, assets=None):
    """Disabled in manual-delivery mode; kept for explicit internal tests/recovery."""
    if MANUAL_DELIVERY_ONLY:
        raise RuntimeError('manual delivery only: automatic website publication is disabled')
    if assets is None:
        assets = _verify_private_assets(package)
        score_package(package)
    _require_human_approval(package)
    article = dict(package.get('article', {}))
    slug = package.get('slug') or 'forexin-content'
    source_link = _clean_public_source_url(package.get('source', {}).get('url'))
    preview_path = package.get('source', {}).get('preview_path', '')
    preview_media = assets.get('source_media') if preview_path else None
    if preview_path and not preview_media:
        raise RuntimeError('approved source media could not be loaded from private staging')
    if preview_media:
        suffix = Path(preview_path).suffix.lower() or '.bin'
        digest = __import__('hashlib').sha256(preview_media).hexdigest()[:20]
        approved_path = 'media/approved/' + digest + suffix
        gh_put(approved_path, preview_media, 'Archive approved media: ' + slug, SITE_REPO, binary=True)
        package.setdefault('source', {})['media_path'] = approved_path
        package['source']['media_url'] = 'https://mbms-1356.github.io/forexin-site-/' + approved_path
        package['source'].pop('preview_url', None)
    audio_url = ''
    audio_path = package.get('review', {}).get('preview_audio_path', '')
    audio = assets.get('audio') if audio_path else None
    if audio_path and not audio:
        raise RuntimeError('approved podcast audio could not be loaded from private staging')
    if audio:
        final_audio_path = 'podcasts/' + slug + '.mp3'
        gh_put(final_audio_path, audio, 'Publish approved podcast: ' + slug, SITE_REPO, binary=True)
        audio_url = 'https://mbms-1356.github.io/forexin-site-/' + final_audio_path
        package.setdefault('podcast', {})['audio_url'] = audio_url
    page = render_article(article, source_link, audio_url)
    gh_put('articles/' + slug + '.html', page, 'Publish approved SEO article: ' + slug)
    index = gh_json('articles/index.json')
    items = []
    if index:
        try: items = json.loads(base64.b64decode(index['content']).decode())
        except Exception: pass
    items = [x for x in items if x.get('slug') != slug]
    items.insert(0, {'slug': slug, 'title': article.get('title', ''),
                     'description': article.get('description', ''),
                     'url': 'articles/' + slug + '.html', 'audio': audio_url,
                     'source': source_link,
                     'published_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})
    gh_put('articles/index.json', json.dumps(items[:200], ensure_ascii=False, indent=2), 'Update approved article index')
    reel_path = package.get('short_video', {}).get('preview_path', '')
    reel = assets.get('reel') if reel_path else None
    if reel_path and not reel:
        raise RuntimeError('approved educational video could not be loaded from private staging')
    if reel:
        final_reel_path = 'reels/' + slug + '.mp4'
        gh_put(final_reel_path, reel, 'Publish approved educational reel: ' + slug, SITE_REPO, binary=True)
        package['short_video']['url'] = 'https://mbms-1356.github.io/forexin-site-/' + final_reel_path
        package['short_video']['status'] = 'published'
    package.setdefault('review', {})['state'] = 'website_published_waiting_for_channel'
    package.setdefault('publishing', {})['website'] = 'published'
    return package


def _telegram_delivery_ledger(publishing):
    ledger = publishing.setdefault('telegram_delivery_ledger', {})
    legacy = {
        'photo': bool(publishing.get('telegram_photo_sent')),
        'audio': bool(publishing.get('telegram_audio_sent')),
        'video': bool(publishing.get('telegram_video_sent')),
    }
    for key, sent in legacy.items():
        if sent and key not in ledger:
            ledger[key] = {'status': 'sent', 'migrated_from_legacy': True}
    for index in publishing.get('telegram_text_chunks_sent', []):
        try:
            key = 'text:' + str(int(index))
        except (TypeError, ValueError):
            continue
        ledger.setdefault(key, {'status': 'sent', 'migrated_from_legacy': True})
    return ledger


def _telegram_deliver(package, key, send, save_private, on_sent=None):
    publishing = package.setdefault('publishing', {})
    ledger = _telegram_delivery_ledger(publishing)
    entry = ledger.get(key)
    status = entry.get('status') if isinstance(entry, dict) else None
    if status == 'sent':
        if on_sent:
            on_sent()
        return
    if status in ('intent', 'unknown', 'rejected'):
        raise RuntimeError('Telegram delivery for ' + key + ' is ' + status + '; manual reconciliation required')

    entry = {'status': 'intent',
             'intent_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    ledger[key] = entry
    # Persist the intent before performing any non-idempotent Telegram call.
    save_private(package)
    try:
        result = send()
    except Exception as exc:
        entry['status'] = 'unknown'
        entry['error_type'] = type(exc).__name__
        entry['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        try:
            save_private(package)
        except Exception as checkpoint_exc:
            print('telegram-unknown-checkpoint-failed:', safe_error(checkpoint_exc))
        raise RuntimeError('Telegram delivery outcome is unknown for ' + key + '; manual reconciliation required') from None
    if not isinstance(result, dict) or result.get('ok') is not True:
        entry['status'] = 'rejected'
        entry['error_type'] = 'telegram-api-rejection'
        entry['updated_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        save_private(package)
        raise RuntimeError('Telegram explicitly rejected delivery for ' + key)

    entry['status'] = 'sent'
    entry['sent_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    result_payload = result.get('result')
    if isinstance(result_payload, dict) and result_payload.get('message_id') is not None:
        entry['message_id'] = result_payload['message_id']
    if on_sent:
        on_sent()
    try:
        save_private(package)
    except Exception:
        # The remote ledger still says intent, which blocks a blind resend.
        raise RuntimeError('Telegram accepted delivery but checkpoint could not be confirmed; manual reconciliation required') from None


def publish_channel_package(package, save_private_package, assets=None):
    """Disabled in manual-delivery mode; kept for explicit internal tests/recovery."""
    if MANUAL_DELIVERY_ONLY:
        raise RuntimeError('manual delivery only: automatic channel publication is disabled')
    if assets is None:
        assets = _verify_private_assets(package)
        if assets.get('quality_changed'):
            score_package(package)
    _require_human_approval(package)
    if not TOKEN:
        raise TelegramNotConfiguredError('Telegram bot credential is not configured')
    if not PUBLISH_CHANNEL_ID:
        raise RuntimeError('CONTENT_PUBLISH_CHANNEL is not configured')
    publishing = package.setdefault('publishing', {})
    ledger = _telegram_delivery_ledger(publishing)
    platform = package.get('platforms', {}).get('telegram', {})
    text = str(platform.get('text') or '').strip()
    article_url = 'https://mbms-1356.github.io/forexin-site-/articles/' + str(package.get('slug') or '') + '.html'
    if article_url not in text:
        text = (text + '\n\n' if text else '') + '📖 مقاله کامل: ' + article_url
    text_chunks = ([text[:1000]] + [text[i:i + 3500] for i in range(1000, len(text), 3500)]) if text else []
    sent_chunks = set(publishing.get('telegram_text_chunks_sent', []))
    for key, entry in ledger.items():
        if key.startswith('text:') and isinstance(entry, dict) and entry.get('status') == 'sent':
            try:
                sent_chunks.add(int(key.split(':', 1)[1]))
            except ValueError:
                pass

    source = package.get('source', {})
    source_path = source.get('preview_path', '')
    source_kind = _private_source_media_kind(source, source_path) if source_path else ''
    source_keys = {'image': 'photo', 'audio': 'source_audio',
                   'video': 'source_video', 'document': 'source_document'}
    source_key = source_keys.get(source_kind)
    if source_path and source_key and ledger.get(source_key, {}).get('status') != 'sent':
        source_data = assets.get('source_media')
        if not source_data:
            raise RuntimeError('private review source media is unavailable')
        suffix = Path(str(source_path)).suffix.lower()
        if source_kind == 'image':
            method, field = 'sendPhoto', 'photo'
            suffix = suffix if suffix in ('.jpg', '.jpeg', '.png', '.webp') else '.jpg'
        elif source_kind == 'audio' and (suffix == '.ogg' or source.get('type') == 'voice'):
            method, field = 'sendVoice', 'voice'
            suffix = '.ogg'
        elif source_kind == 'audio':
            method, field = 'sendAudio', 'audio'
            suffix = suffix if suffix in ('.mp3', '.m4a') else '.mp3'
        elif source_kind == 'video':
            method, field = 'sendVideo', 'video'
            suffix = suffix if suffix in ('.mp4', '.mov', '.mkv', '.webm') else '.mp4'
        else:
            method, field = 'sendDocument', 'document'
            suffix = suffix or '.bin'
        filename = 'source-' + str(package.get('slug') or 'forexin') + suffix

        def mark_source_sent():
            publishing['telegram_' + source_key + '_sent'] = True
            if source_kind == 'image':
                publishing['telegram_photo_sent'] = True
            if text_chunks:
                sent_chunks.add(0)
                publishing['telegram_text_chunks_sent'] = sorted(sent_chunks)

        _telegram_deliver(
            package, source_key,
            lambda: tg_upload(method, field, filename, source_data, PUBLISH_CHANNEL_ID,
                              text_chunks[0] if text_chunks else '', raise_errors=True),
            save_private_package, mark_source_sent)

    for index, chunk in enumerate(text_chunks):
        key = 'text:' + str(index)
        if index in sent_chunks or (source_path and index == 0):
            continue

        def mark_text_sent(index=index):
            sent_chunks.add(index)
            publishing['telegram_text_chunks_sent'] = sorted(sent_chunks)

        _telegram_deliver(
            package, key,
            lambda chunk=chunk: tg('sendMessage', {'chat_id': PUBLISH_CHANNEL_ID, 'text': chunk,
                                                  'disable_web_page_preview': 'true'}),
            save_private_package, mark_text_sent)

    audio_path = package.get('review', {}).get('preview_audio_path', '')
    if audio_path and ledger.get('audio', {}).get('status') != 'sent':
        audio = assets.get('audio')
        if not audio:
            raise RuntimeError('private review audio is unavailable')
        _telegram_deliver(
            package, 'audio',
            lambda: tg_upload('sendAudio', 'audio', package.get('slug', 'podcast') + '.mp3',
                              audio, PUBLISH_CHANNEL_ID, 'نسخه صوتی محتوای تأییدشده',
                              raise_errors=True),
            save_private_package, lambda: publishing.__setitem__('telegram_audio_sent', True))

    reel_path = package.get('short_video', {}).get('preview_path', '')
    if reel_path and ledger.get('video', {}).get('status') != 'sent':
        reel = assets.get('reel')
        if not reel:
            raise RuntimeError('private review video is unavailable')
        _telegram_deliver(
            package, 'video',
            lambda: tg_upload('sendVideo', 'video', package.get('slug', 'reel') + '.mp4',
                              reel, PUBLISH_CHANNEL_ID, 'ریلز آموزشی تأییدشده',
                              raise_errors=True),
            save_private_package, lambda: publishing.__setitem__('telegram_video_sent', True))
    publishing['telegram'] = 'published'
    package.setdefault('review', {})['state'] = 'published'
    save_private_package(package)
    return package


# Panel keyboards live in content_panel.py (operations dashboard).
# Names are re-exported above for backward compatibility with old messages.


def gh_json(path, repo=SITE_REPO, token=None):
    token = token if token is not None else (STAGING_PAT if repo == DRAFT_REPO else PAT)
    token = str(token or '').strip()
    if not token:
        return None
    try:
        raw = http('https://api.github.com/repos/' + repo + '/contents/' + path,
                   headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json'})
        return json.loads(raw)
    except Exception:
        return None


def gh_put(path, content, message, repo=SITE_REPO, binary=False, token=None):
    token = token if token is not None else (STAGING_PAT if repo == DRAFT_REPO else PAT)
    token = str(token or '').strip()
    if not token:
        raise RuntimeError('GitHub write credential is not configured for the target repository')
    old = gh_json(path, repo, token)
    body = {'message': message, 'content': base64.b64encode(content if binary else content.encode('utf-8')).decode()}
    if old and old.get('sha'):
        body['sha'] = old['sha']
    http('https://api.github.com/repos/' + repo + '/contents/' + path,
         data=json.dumps(body).encode(), method='PUT', headers={
             'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
             'Content-Type': 'application/json', 'User-Agent': 'ForexinContentAgent'})


def gh_text(path, repo=SITE_REPO, token=None):
    if path.startswith('content-control/') and repo == SITE_REPO and token is None:
        repo, token = DRAFT_REPO, STAGING_PAT
    token = token if token is not None else (STAGING_PAT if repo == DRAFT_REPO else PAT)
    item = gh_json(path, repo, token)
    if not item or 'content' not in item:
        return ''
    try:
        return base64.b64decode(item['content']).decode('utf-8')
    except Exception:
        return ''


def validate_private_staging():
    if not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+', TOKEN):
        raise RuntimeError('content Telegram credential is missing or invalid')
    if not re.fullmatch(r'[1-9][0-9]*', CONTENT_ADMIN_CHAT_ID):
        raise RuntimeError('a private one-to-one human reviewer is required')
    if DRAFT_REPO.casefold() != EXPECTED_DRAFT_REPO.casefold():
        raise RuntimeError('private staging repository is not the approved destination')
    if not STAGING_PAT:
        raise RuntimeError('private staging credential is not configured')
    try:
        raw = http(
            'https://api.github.com/repos/' + EXPECTED_DRAFT_REPO,
            headers={'Authorization': 'Bearer ' + STAGING_PAT,
                     'Accept': 'application/vnd.github+json',
                     'User-Agent': 'ForexinContentAgent'},
            timeout=20,
        )
        metadata = json.loads(raw)
    except Exception:
        raise RuntimeError('private staging repository access check failed') from None
    if not isinstance(metadata, dict):
        raise RuntimeError('private staging repository response is invalid')
    if (str(metadata.get('full_name', '')).casefold() != EXPECTED_DRAFT_REPO.casefold()
            or metadata.get('private') is not True):
        raise RuntimeError('approved staging repository must exist and be private')
    permissions = metadata.get('permissions')
    if not isinstance(permissions, dict) or permissions.get('push') is not True:
        raise RuntimeError('private staging credential lacks repository write access')
    return True


def is_content_admin(chat_id):
    try:
        configured = str(json.loads(Path('admin.json').read_text()).get('id', '')).strip()
    except Exception:
        configured = ''
    if not configured:
        configured = CONTENT_ADMIN_CHAT_ID
    return bool(configured) and str(chat_id) == configured


def draft_keyboard(item, admin=False):
    package_id = str(item.get('id', ''))
    if not package_id:
        return None
    buttons = [[{'text': '👁 مشاهده', 'callback_data': 'view:' + package_id}]]
    if admin and item.get('status') not in ('approved', 'published', 'rejected'):
        buttons.append([
            {'text': '✅ بررسی شد', 'callback_data': 'approve:' + package_id},
            {'text': '🚫 رد', 'callback_data': 'reject:' + package_id},
        ])
    return {'inline_keyboard': buttons}


def put_json(path, value, message, repo=DRAFT_REPO, token=None):
    if path.startswith('content-control/'):
        repo, token = DRAFT_REPO, STAGING_PAT
    gh_put(path, json.dumps(value, ensure_ascii=False, indent=2), message, repo, token=token)


def save_private_package(package):
    save_package(package,
                 lambda path: gh_text(path, DRAFT_REPO, STAGING_PAT),
                 lambda path, value, message: put_json(path, value, message, DRAFT_REPO, STAGING_PAT))


def approved_public_copy(package):
    """Project a package onto explicitly approved public deliverable fields."""
    source_in = package.get('source') or {}
    article_in = package.get('article') or {}
    seo_in = package.get('seo') or {}
    podcast_in = package.get('podcast') or {}
    video_in = package.get('short_video') or {}
    quality_in = package.get('quality') or {}
    def pick(mapping, fields):
        return {key: json.loads(json.dumps(mapping[key], ensure_ascii=False))
                for key in fields if key in mapping}

    source = pick(source_in, ('type', 'media_type'))
    source_url = _clean_public_source_url(source_in.get('url'))
    if source_url:
        source['url'] = source_url
    media_path = str(source_in.get('media_path') or '')
    if media_path.startswith('media/approved/') and '..' not in media_path.split('/'):
        source['media_path'] = media_path
        media_url = _clean_public_asset_url(source_in.get('media_url'), 'media/approved/')
        expected = PUBLIC_SITE_BASE + media_path
        if media_url == expected:
            source['media_url'] = media_url

    article = pick(article_in, ('title', 'description', 'excerpt', 'keywords', 'category', 'body'))
    seo = pick(seo_in, ('title', 'description', 'slug', 'canonical_path', 'keywords', 'image_alt', 'hashtags'))
    podcast = pick(podcast_in, ('script',))
    podcast_url = _clean_public_asset_url(podcast_in.get('audio_url'), 'podcasts/')
    if podcast_url:
        podcast['audio_url'] = podcast_url
    short_video = pick(video_in, ('hooks', 'script', 'duration_seconds', 'caption_overlay', 'cta', 'status', 'format', 'aspect_ratio'))
    reel_url = _clean_public_asset_url(video_in.get('url'), 'reels/')
    if reel_url:
        short_video['url'] = reel_url
    allowed_platform_fields = ('caption', 'text', 'description', 'title', 'hashtags', 'tags')
    platforms = {
        name: pick(item, allowed_platform_fields)
        for name, item in (package.get('platforms') or {}).items()
        if name in ('instagram', 'telegram', 'whatsapp', 'tiktok', 'youtube', 'linkedin', 'x')
        and isinstance(item, dict)
    }
    result = pick(package, ('schema_version', 'id', 'slug', 'status', 'created_at', 'updated_at'))
    result.update({
        'source': source,
        'article': article,
        'seo': seo,
        'podcast': podcast,
        'short_video': short_video,
        'platforms': platforms,
        'quality': {'score': quality_in.get('score')} if isinstance(quality_in.get('score'), (int, float)) else {},
    })
    return result


def save_public_package(package):
    if MANUAL_DELIVERY_ONLY:
        raise RuntimeError('manual delivery only: public package save is disabled')
    if package.get('status') not in ('approved', 'published') or not quality_gate_passed(package):
        raise ValueError('public package save requires approval and a fully passing Quality Gate')
    public_package = approved_public_copy(package)
    public_put = lambda path, value, message: gh_put(
        path, json.dumps(value, ensure_ascii=False, indent=2), message, SITE_REPO, token=PAT)
    save_package(public_package,
                 lambda path: gh_text(path, SITE_REPO, PAT),
                 public_put)


def state_load():
    global _STATE_CACHE
    if _STATE_CACHE is not None:
        return _STATE_CACHE
    x = gh_json(STATE_PATH, SELF_REPO)
    if not x:
        _STATE_CACHE = {'offset': 0, 'seen': []}
        return _STATE_CACHE
    try:
        loaded = json.loads(base64.b64decode(x['content']).decode())
    except Exception:
        loaded = {'offset': 0, 'seen': []}
    _STATE_CACHE = {'offset': int(loaded.get('offset', 0)),
                    'seen': [str(v) for v in loaded.get('seen', [])],
                    'failures': loaded.get('failures', [])}
    return _STATE_CACHE


_STATE_CACHE = None


def state_save(st):
    """Persist offset/seen with a retry; never silently lose the offset.

    The in-memory cache is updated first so a failed GitHub write cannot
    rewind the Telegram offset and replay the same update forever.
    """
    global _STATE_CACHE
    st['seen'] = [str(x) for x in st.get('seen', [])][-300:]
    _STATE_CACHE = {'offset': int(st.get('offset', 0)), 'seen': list(st['seen']),
                    'failures': list(st.get('failures', []))}
    body = json.dumps(_STATE_CACHE, ensure_ascii=False, indent=2)
    last = None
    for attempt in range(3):
        try:
            gh_put(STATE_PATH, body, 'Update content agent state', SELF_REPO)
            return True
        except Exception as exc:  # keep the cached offset; retry next cycle
            last = exc
            print('state-save-failed:', safe_error(exc), 'attempt', attempt + 1)
            time.sleep(2 ** attempt)
    print('state-save-giving-up-offset-kept-in-memory:', safe_error(last))
    return False


def update_priority(update):
    """Handle commands and approvals before expensive media/LLM work."""
    msg = update.get('message') or {}
    text = (msg.get('text') or '').strip().lower()
    if text in ('/start', '/help', '/status', '/control', '/drafts'):
        return 0
    if update.get('callback_query'):
        return 1
    if msg.get('chat', {}).get('type') == 'private' and msg.get('text'):
        return 2
    return 3


def record_failure(st, update_id, error):
    failures = st.setdefault('failures', [])
    failures.insert(0, {'update_id': str(update_id), 'error': safe_error(error), 'at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'status': 'retry_pending'})
    st['failures'] = failures[:50]


def health_report(st):
    external = run_checks()
    report, failures, critical_failures = format_report(external)
    degraded = [x for x in failures if x not in critical_failures]
    return (report + '\n\n'
            f"وضعیت بحرانی: {'❌ ' + ', '.join(critical_failures) if critical_failures else '✅ ندارد'}\n"
            f"وضعیت ناپایدار بیرونی: {'⚠️ ' + ', '.join(degraded) if degraded else '✅ ندارد'}\n\n"
            'جزئیات کارخانه محتوا:\n'
            f"Telegram token: {'✅' if TOKEN else '❌'}\n"
            f"GitHub token: {'✅' if PAT else '❌'}\n"
            f"LLM key: {'✅' if OPENROUTER else '⚠️ ندارد'}\n"
            f"Transcription key: {'✅' if GROQ else '⚠️ ندارد'}\n"
            f"آخرین offset: {st.get('offset', 0)}\n"
            f"خطاهای در صف بازبینی: {len(st.get('failures', []))}\n\n"
            f"فضای خصوصی: {DRAFT_REPO} ({'✅ توکن تنظیم شده' if STAGING_PAT else '❌ توکن staging تنظیم نشده'})\n\n"
            'پردازش‌های شکست‌خورده در اجرای بعدی قابل بررسی هستند.')


def quality_report(index):
    total = len(index)
    drafts = sum(1 for x in index if x.get('status') in ('draft', 'draft_ready', 'waiting_for_approval'))
    approved = sum(1 for x in index if x.get('status') in ('approved', 'published'))
    rejected = sum(1 for x in index if x.get('status') == 'rejected')
    failed = sum(1 for x in index if x.get('status') == 'failed')
    low = [x for x in index if int(x.get('score') or 0) < 90]
    return ('🧪 پنل کنترل کیفیت\n\n'
            f'کل بسته‌ها: {total}\n'
            f'نیازمند بررسی: {drafts}\n'
            f'تأییدشده/منتشرشده: {approved}\n'
            f'ردشده: {rejected}\n'
            f'خطادار: {failed}\n'
            f'امتیاز زیر ۹۰: {len(low)}\n\n'
            'قواعد اجباری: هشدار ریسک، نبود تضمین سود، نبود سیگنال قطعی، منبع مشخص و بررسی انسانی.\n'
            'هیچ بسته‌ای بدون عبور از Quality Gate و تأیید مدیر منتشر نمی‌شود.')


def build_research(index):
    topics = []
    for item in index[:20]:
        title = (item.get('title') or '').strip()
        if title and title not in topics:
            topics.append(title)
    seeds = topics[:5] or ['مدیریت ریسک در LIT', 'روانشناسی معامله‌گری', 'تحلیل ساختار بازار']
    ideas = []
    templates = [
        ('اشتباهات رایج', 'اشتباهات رایج در موضوع «{topic}» و روش جلوگیری آموزشی از آن‌ها'),
        ('چک‌لیست', 'چک‌لیست عملی و غیرسیگنالی برای بررسی «{topic}» قبل از تصمیم‌گیری'),
        ('پرسش مخاطب', 'پاسخ آموزشی به پرسش‌های پرتکرار درباره «{topic}»'),
        ('مقایسه مفهومی', 'تفاوت «{topic}» با برداشت‌های نادرست رایج در میان معامله‌گران'),
        ('مطالعه موردی', 'مطالعه موردی آموزشی درباره «{topic}» بدون تضمین نتیجه معاملاتی'),
    ]
    for i, topic in enumerate(seeds):
        kind, title = templates[i % len(templates)]
        ideas.append({'title': title.format(topic=topic), 'format': kind,
                      'source_topic': topic, 'status': 'idea',
                      'risk_note': 'صرفاً آموزشی؛ بدون سیگنال و تضمین سود'})
    return {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'ideas': ideas}


def build_calendar(index):
    ideas = build_research(index)['ideas']
    formats = ['مقاله سایت', 'پست تلگرام', 'ریلز آموزشی', 'پادکست کوتاه', 'پست لینکدین', 'استوری پرسش‌وپاسخ', 'مرور هفتگی']
    days = ['شنبه', 'یکشنبه', 'دوشنبه', 'سه‌شنبه', 'چهارشنبه', 'پنجشنبه', 'جمعه']
    entries = []
    for i, day in enumerate(days):
        idea = ideas[i % len(ideas)]
        entries.append({'day': day, 'format': formats[i], 'title': idea['title'], 'status': 'planned'})
    return {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'entries': entries}


def live_research(index):
    """Read public Google News RSS results; never auto-publishes or copies articles."""
    local = build_research(index)
    topics = [x.get('source_topic', '') for x in local['ideas'][:3]]
    queries = ['فارکس مدیریت ریسک آموزش'] + [x for x in topics if x]
    items = []
    seen = set()
    for query in queries[:4]:
        url = 'https://news.google.com/rss/search?q=' + urllib.parse.quote(query) + '&hl=fa&gl=IR&ceid=IR:fa'
        try:
            root = ET.fromstring(http(url, timeout=20))
        except Exception:
            continue
        for item in root.findall('./channel/item')[:5]:
            link = (item.findtext('link') or '').strip()
            title = (item.findtext('title') or '').strip()
            if not link or not title or link in seen:
                continue
            seen.add(link)
            items.append({'query': query, 'title': title, 'source_url': link,
                          'published_at': (item.findtext('pubDate') or '').strip(),
                          'use': 'تحقیق و ایده‌پردازی؛ قبل از انتشار راستی‌آزمایی شود'})
    return {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'queries': queries, 'items': items[:15], 'internal_ideas': local['ideas']}


def competitor_report(config):
    competitors = config.get('competitors', []) if isinstance(config, dict) else []
    report = {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'competitors': [], 'note': 'منابع عمومی برای تحقیق؛ قبل از انتشار راستی‌آزمایی شود.'}
    for competitor in competitors[:10]:
        name = str(competitor.get('name') or '').strip()
        query = str(competitor.get('query') or name).strip()
        if not name or not query:
            continue
        articles = []
        url = 'https://news.google.com/rss/search?q=' + urllib.parse.quote(query) + '&hl=fa&gl=IR&ceid=IR:fa'
        try:
            root = ET.fromstring(http(url, timeout=20))
            for item in root.findall('./channel/item')[:5]:
                title = (item.findtext('title') or '').strip()
                link = (item.findtext('link') or '').strip()
                if title and link:
                    articles.append({'title': title, 'source_url': link, 'published_at': (item.findtext('pubDate') or '').strip()})
        except Exception:
            pass
        report['competitors'].append({'name': name, 'platform': competitor.get('platform', 'public-web'), 'query': query, 'items': articles,
                                      'content_gap_prompt': f'چه زاویه آموزشی متفاوتی برای موضوعات «{name}» می‌توان تولید کرد؟'})
    return report


def discover_competitors():
    """Discover public publishers from RSS only; never collect follower identities."""
    queries = ['فارکس آموزش', 'مدیریت سرمایه فارکس', 'استراتژی LIT', 'روانشناسی ترید']
    candidates = {}
    for query in queries:
        url = 'https://news.google.com/rss/search?q=' + urllib.parse.quote(query) + '&hl=fa&gl=IR&ceid=IR:fa'
        try:
            root = ET.fromstring(http(url, timeout=20))
        except Exception:
            continue
        for item in root.findall('./channel/item')[:10]:
            source = item.find('source')
            name = (source.text or '').strip() if source is not None else ''
            link = (item.findtext('link') or '').strip()
            title = (item.findtext('title') or '').strip()
            if not name:
                name = urllib.parse.urlparse(link).netloc
            if not name:
                continue
            row = candidates.setdefault(name, {'name': name, 'platform': 'public-web', 'queries': [], 'examples': []})
            if query not in row['queries']:
                row['queries'].append(query)
            if title and link and len(row['examples']) < 3:
                row['examples'].append({'title': title, 'source_url': link})
    return {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'candidates': sorted(candidates.values(), key=lambda x: len(x['queries']), reverse=True)[:20],
            'note': 'این فهرست فقط از منابع عمومی ساخته شده و قبل از فعال‌سازی نیاز به بررسی انسانی دارد.'}


def growth_plan():
    return {
        'principles': ['رضایت کاربر', 'عدم پیام انبوه', 'عدم استخراج فهرست اعضا', 'ارزش آموزشی قبل از دعوت'],
        'actions': [
            {'channel': 'SEO', 'action': 'ساخت مقاله‌های متمایز بر اساس شکاف محتوایی و دعوت اختیاری به کانال رایگان'},
            {'channel': 'Social', 'action': 'انتشار ریلز و پاسخ‌های آموزشی در صفحات عمومی، بدون تبلیغ مزاحم یا کپی محتوا'},
            {'channel': 'Lead magnet', 'action': 'ارائه چک‌لیست مدیریت ریسک یا درس رایگان با عضویت اختیاری و قابل لغو'},
            {'channel': 'Measurement', 'action': 'استفاده از لینک‌های UTM و گزارش تعداد کلیک، عضویت و تبدیل بدون ذخیره اطلاعات حساس'},
        ],
        'disclaimer': 'هیچ کاربر رقیب به‌صورت خودکار شناسایی، پیام‌دهی یا دعوت نمی‌شود.'
    }


def build_question_insights(rows):
    """Turn unanswered questions into review-only FAQ and challenge candidates."""
    clean = [x for x in rows if x.get('question')]
    clean.sort(key=lambda x: (int(x.get('count', 1)), x.get('last_seen', 0)), reverse=True)
    faq = []
    challenges = []
    for row in clean[:30]:
        question = str(row['question']).strip()
        faq.append({'id': row.get('id'), 'question': question, 'priority': int(row.get('count', 1)), 'status': 'needs_review',
                    'answer_instruction': 'از آرشیو آموزشی تأییدشده پاسخ کوتاه فارسی بساز؛ ادعای سود و سیگنال ممنوع.'})
        challenges.append({'id': 'question-' + str(row.get('id')), 'category': 'پرسش کاربران',
                           'question': question, 'status': 'needs_review',
                           'note': 'قبل از فعال‌سازی، پاسخ صحیح و گزینه‌های انحرافی باید توسط مدیر بررسی شوند.'})
    return {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'total_questions': len(clean), 'faq_candidates': faq[:20], 'challenge_candidates': challenges[:20],
            'policy': 'این خروجی فقط پیشنهاد است و خودکار منتشر یا فعال نمی‌شود.'}


def candidate_keyboard(kind, candidate_id, admin):
    if not admin:
        return {'inline_keyboard': [[{'text': '👁 مشاهده', 'callback_data': f'candidate-view:{kind}:{candidate_id}'}]]}
    return {'inline_keyboard': [[
        {'text': '👁 مشاهده', 'callback_data': f'candidate-view:{kind}:{candidate_id}'},
        {'text': '✅ تأیید', 'callback_data': f'candidate-approve:{kind}:{candidate_id}'},
        {'text': '🚫 رد', 'callback_data': f'candidate-reject:{kind}:{candidate_id}'},
        {'text': '🚀 فعال‌سازی', 'callback_data': f'candidate-activate:{kind}:{candidate_id}'},
    ]]}


def file_bytes(file_id):
    f = tg('getFile', {'file_id': file_id})['result']['file_path']
    return http('https://api.telegram.org/file/bot' + TOKEN + '/' + f, timeout=180)


def intake_state(st, chat_id, mode=None):
    states = st.setdefault('intake', {})
    key = str(chat_id)
    if mode is not None:
        states[key] = mode
    return states.get(key, '')


def transcribe(data, name='media.mp3'):
    if not GROQ or len(data) > 24 * 1024 * 1024: return ''
    boundary = '----ForexinBoundary' + str(int(time.time()))
    parts = []
    def field(k, v):
        parts.append(('--' + boundary + '\r\nContent-Disposition: form-data; name="' + k + '"\r\n\r\n' + v + '\r\n').encode())
    field('model', 'whisper-large-v3-turbo')
    field('language', 'fa')
    parts.append(('--' + boundary + '\r\nContent-Disposition: form-data; name="file"; filename="' + name + '"\r\nContent-Type: application/octet-stream\r\n\r\n').encode() + data + b'\r\n')
    body = b''.join(parts) + ('--' + boundary + '--\r\n').encode()
    try:
        out = http('https://api.groq.com/openai/v1/audio/transcriptions', body, {
            'Authorization': 'Bearer ' + GROQ, 'Content-Type': 'multipart/form-data; boundary=' + boundary}, 180)
        return json.loads(out).get('text', '').strip()
    except Exception:
        return ''


def vision_analyze(data, name='image.jpg'):
    if not data or len(data) > 12 * 1024 * 1024:
        return ''
    if (name or '').lower().endswith('trade-report.jpg'):
        try:
            from trade_report import VISION_PROMPT
            _vision_prompt = VISION_PROMPT
        except Exception:
            _vision_prompt = ''
    else:
        _vision_prompt = ''
    prompt_text = _vision_prompt or 'این تصویر را با دقت و فقط بر اساس چیزهایی که واقعاً دیده می‌شود بررسی کن. پاسخ فارسی را دقیقاً با این بخش‌ها بده: «متن قابل‌خواندن تصویر»، «مشاهدات قطعی درباره چیدمان یا نمودار»، «بخش‌های ناخوانا یا نامطمئن». متن را حدس نزن و اگر خوانا نیست بنویس ناخوانا. درباره بروکر، سرمایه، سود، نهادها یا پیام آموزشی چیزی اضافه نکن مگر اینکه در خود تصویر به‌وضوح دیده شود. هیچ سیگنال خرید/فروش یا پیش‌بینی قطعی نده.'
    if OPENROUTER:
        mime = 'image/png' if name.lower().endswith('.png') else 'image/jpeg'
        models = FREE_VISION_MODELS if FREE_ONLY else (PAID_VISION_MODEL,) + FREE_VISION_MODELS
        for model in models:
            try:
                payload = {'model': model, 'messages': [{
                    'role': 'user', 'content': [
                        {'type': 'text', 'text': prompt_text},
                        {'type': 'image_url', 'image_url': {'url': 'data:' + mime + ';base64,' + base64.b64encode(data).decode()}}
                    ]}], 'temperature': 0.2, 'max_tokens': 900}
                raw = http('https://openrouter.ai/api/v1/chat/completions', json.dumps(payload).encode(), {
                    'Authorization': 'Bearer ' + OPENROUTER, 'Content-Type': 'application/json'})
                content = json.loads(raw)['choices'][0]['message']['content'].strip()
                if content:
                    return content
            except Exception:
                continue
    # Free local fallback: OCR only, no invented vision claims.
    try:
        local_text = ocr_image(data, name)
    except Exception:
        local_text = ''
    if _vision_prompt:
        # Trade-report mode needs structured levels; never fabricate them
        # from OCR alone. The caller will ask the admin for corrections.
        return ''
    return local_text


def make_article(source, transcript, brief=None):
    evidence_block = ''
    if brief:
        try:
            from source_analysis import render_evidence_prompt
            evidence_block = render_evidence_prompt(brief) + '\n'
        except Exception:
            evidence_block = ''
    prompt = evidence_block + '''از محتوای آموزشی زیر فقط JSON معتبر تولید کن. موضوع فارکس و LIT است. ادعای سود قطعی، سیگنال خرید/فروش و وعده درآمد ممنوع است. پاسخ فارسی باشد.
فیلدها: slug انگلیسی کوتاه، title فارسی، seo_title حداکثر 60 کاراکتر، description حداکثر 155 کاراکتر، keywords آرایه 5 تا 8تایی، body آرایه‌ای از 5 تا 8 پاراگراف آموزشی، excerpt یک پاراگراف، podcast_script متن روان 3 تا 5 دقیقه‌ای، reel_script متن مستقل و کامل 160 تا 220 کلمه‌ای برای یک ویدیوی عمودی آموزشی کامل؛ مدت ویدیو باید از طول واقعی صوت به دست بیاید و هرگز به 45 ثانیه بریده نشود، category.
منبع را تحریف نکن و اگر نکته‌ای نامطمئن است آن را قطعی ننویس. podcast_script باید برای خواندن انسانی باشد: جمله‌های کوتاه، لحن گفتاری محترمانه، مکث طبیعی با ویرگول و نقطه، بدون تیتر، بولت، ایموجی، Markdown یا توضیح داخل پرانتز. متن صوتی نباید چیزی بیشتر از منبع ادعا کند.
reel_script باید روایتی مستقل و کامل از همان موضوع باشد؛ با شروع قلاب‌دار، توضیح روشن، یک مثال آموزشی، جمع‌بندی و دعوت غیرتحمیلی به مطالعه ادامه مطلب. ادعای سود قطعی یا سیگنال نداشته باشد.
CONTENT:
''' + source[:12000] + '\nTRANSCRIPT:\n' + transcript[:30000]
    def _parse_json_text(text):
        text = (text or '').replace('```json', '').replace('```', '').strip()
        start, end = text.find('{'), text.rfind('}')
        if start < 0 or end <= start:
            return None
        try:
            value = json.loads(text[start:end + 1])
            return value if isinstance(value, dict) else None
        except Exception:
            return None

    def _local_article():
        # Zero-cost extractive fallback: build a review draft directly from
        # the admin's own source text. No invented claims, no external API.
        combined = ' '.join(x for x in ((source or '')[:12000], (transcript or '')[:30000]) if x).strip()
        combined = re.sub(r'\s+', ' ', combined)
        if not combined:
            return None
        sentences = [s.strip() for s in re.split(r'(?<=[.!؟\n])\s+', combined) if s.strip()]
        body = sentences[:8] or [combined[:1200]]
        words = re.findall(r'[آ-ی]{3,}', combined)
        keywords = []
        for word in words:
            if word not in keywords and len(keywords) < 8:
                keywords.append(word)
        title = (body[0][:70] if body else 'آموزش فارکس Forexin').strip()
        excerpt = ' '.join(body[:2])[:500]
        script = ' '.join(body)[:2500]
        return {'slug': 'forexin-lesson-' + str(int(time.time())), 'title': title,
                'seo_title': title[:60], 'description': excerpt[:155],
                'keywords': keywords or ['فارکس', 'آموزش'], 'body': body,
                'excerpt': excerpt, 'podcast_script': script,
                'reel_script': script[:1800], 'category': 'آموزش',
                '_provider': 'local_free_fallback'}

    # 1) OpenRouter free models (require the free OpenRouter key only).
    if OPENROUTER:
        models = FREE_TEXT_MODELS if FREE_ONLY else (PAID_TEXT_MODEL,) + FREE_TEXT_MODELS
        for model in models:
            try:
                payload = {'model': model, 'messages': [
                    {'role': 'system', 'content': 'You produce safe, factual Persian educational content. Return JSON only.'},
                    {'role': 'user', 'content': prompt}], 'temperature': 0.3}
                if model == PAID_TEXT_MODEL:
                    payload['response_format'] = {'type': 'json_object'}
                raw = http('https://openrouter.ai/api/v1/chat/completions', json.dumps(payload).encode(), {
                    'Authorization': 'Bearer ' + OPENROUTER, 'Content-Type': 'application/json'})
                parsed = _parse_json_text(json.loads(raw)['choices'][0]['message']['content'])
                if parsed:
                    return parsed
            except Exception:
                continue
    # 2) Groq free tier (chat model), same JSON contract.
    if GROQ:
        try:
            payload = {'model': 'llama-3.3-70b-versatile', 'messages': [
                {'role': 'system', 'content': 'You produce safe, factual Persian educational content. Return JSON only.'},
                {'role': 'user', 'content': prompt}], 'temperature': 0.3,
                'response_format': {'type': 'json_object'}}
            raw = http('https://api.groq.com/openai/v1/chat/completions', json.dumps(payload).encode(), {
                'Authorization': 'Bearer ' + GROQ, 'Content-Type': 'application/json'})
            parsed = _parse_json_text(json.loads(raw)['choices'][0]['message']['content'])
            if parsed:
                return parsed
        except Exception:
            pass
    # 3) Fully local, zero-cost fallback.
    return _local_article()


def slugify(s):
    s = re.sub(r'[^a-zA-Z0-9 -]', '', s or '').lower().strip().replace(' ', '-')
    return (s[:70] or 'forexin-lesson-' + str(int(time.time())))


def render_article(a, source_link, audio_url=''):
    title = html.escape(a.get('title', 'آموزش جدید Forexin'))
    desc = html.escape(a.get('description', a.get('excerpt', '')[:155]))
    slug = slugify(a.get('slug'))
    body = ''.join('<p>' + html.escape(str(p)).replace('\n', '<br>') + '</p>' for p in a.get('body', []))
    keys = ', '.join(html.escape(str(x)) for x in a.get('keywords', []))
    audio = ('<p><audio controls preload="none" src="' + html.escape(audio_url) + '"></audio></p>' if audio_url else '')
    return f'''<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} | Forexin</title><meta name="description" content="{desc}"><meta name="keywords" content="{keys}"><link rel="canonical" href="https://mbms-1356.github.io/forexin-site-/articles/{slug}.html"><meta property="og:type" content="article"><meta property="og:title" content="{title}"><meta property="og:description" content="{desc}"><script type="application/ld+json">{json.dumps({'@context':'https://schema.org','@type':'Article','headline':a.get('title',''),'description':a.get('description',''),'inLanguage':'fa','mainEntityOfPage':source_link}, ensure_ascii=False)}</script><style>body{{max-width:850px;margin:40px auto;padding:0 20px;font-family:Tahoma,Arial;line-height:2;color:#18232b;background:#f8fbfa}}article{{background:white;padding:28px;border-radius:18px;box-shadow:0 8px 30px #1231}}h1{{color:#0d6658}}.meta{{color:#607d78;font-size:.9em}}audio{{width:100%}}a{{color:#0d6658}}</style></head><body><div id="nav"></div><main><article><h1>{title}</h1><div class="meta">دسته: {html.escape(str(a.get('category','آموزش')))} · منبع آموزشی: کانال Base</div>{audio}{body}<hr><p>⚠️ این مطلب صرفاً آموزشی است و توصیه معاملاتی یا تضمین سود نیست.</p><p><a href="{html.escape(source_link)}">مشاهده منبع اصلی</a></p></article></main><footer style="text-align:center;padding:24px;color:#607d78">⚠️ این محتوا صرفاً آموزشی است. <a href="https://t.me/TurkaslaniSiteBot?start=article" rel="noopener">پشتیبانی تلگرام</a> · <a href="https://mbms-1356.github.io/forexin-site-/">خانه سایت</a></footer><script src="../nav.js"></script></body></html>'''


def make_audio(script):
    if not script: return None
    try:
        import asyncio, edge_tts
        script = normalize_fa_speech(str(script))
        if not script:
            return None
        with tempfile.NamedTemporaryFile(suffix='.mp3', delete=False) as temp_audio:
            path = temp_audio.name
        async def go():
            await edge_tts.Communicate(script, 'fa-IR-DilaraNeural', rate='-4%', pitch='+1Hz').save(path)
        try:
            asyncio.run(go())
            return Path(path).read_bytes() if Path(path).exists() else None
        finally:
            Path(path).unlink(missing_ok=True)
    except Exception:
        return None


def normalize_fa_speech(text):
    """Prepare spoken Persian without changing the display/article text."""
    text = re.sub(r'https?://\S+', ' لینک ', text or '')
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'[*_#`]+', '', text)
    text = re.sub(r'\[([^\]]*)\]', r'، \1، ', text)
    text = re.sub(r'[()]', '،', text)
    replacements = (
        ('Order Block', 'اُردر بلاک'), ('Imbalance', 'ایمبالانس'),
        ('Premium', 'پریمیوم'), ('Discount', 'دیسکانت'), ('CHOCH', 'چنج آو کاراکتر'),
        ('FOMO', 'فومو'), ('Forex', 'فارکس'), ('LIT', 'ال آی تی'),
        ('POI', 'پی او آی'), ('BOS', 'بی او اس'), ('Sweep', 'سویپ'),
        ('R:R', 'ریسک به بازده'),
    )
    for source, spoken in replacements:
        text = re.sub(re.escape(source), spoken, text, flags=re.IGNORECASE)
    text = text.replace('%', ' درصد ').replace('$', ' دلار ')
    text = text.translate(str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹'))
    text = re.sub(r'\s*([:;—–])\s*', '، ', text)
    text = re.sub(r'[•\*]+', '، ', text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


def handle_post(post):
    if not CONTENT_ADMIN_CHAT_ID:
        return 'review-admin-not-configured'
    chat = post.get('chat', {})
    username = (chat.get('username') or '').lower()
    if username not in BASE_NAMES: return 'ignored-channel'
    caption = post.get('caption', '') or post.get('text', '')
    media = None; name = 'media.bin'; image_text = ''; image_analysis = ''
    if post.get('video'):
        media = file_bytes(post['video']['file_id']); name = 'video.mp4'
    elif post.get('audio'):
        media = file_bytes(post['audio']['file_id']); name = post['audio'].get('file_name', 'audio.mp3')
    elif post.get('voice'):
        media = file_bytes(post['voice']['file_id']); name = 'voice.ogg'
    elif post.get('document'):
        doc = post['document']; n = (doc.get('file_name') or '').lower()
        if any(n.endswith(x) for x in ('.mp3','.m4a','.wav','.ogg','.mp4','.mov','.mkv')):
            media = file_bytes(doc['file_id']); name = doc.get('file_name', name)
    elif post.get('photo'):
        media = file_bytes(post['photo'][-1]['file_id'])
        name = 'channel-image.jpg'
        image_text = ocr_image(media, name)
        image_analysis = vision_analyze(media, name)
    transcript = transcribe(media, name) if media else ''
    source_link = 'https://t.me/' + (chat.get('username') or '') + '/' + str(post.get('message_id'))
    # Evidence first for channel posts too: frames + transcript + OCR.
    from file_intake import video_frames as _video_frames
    from source_analysis import attach_evidence, build_evidence
    _frames = _video_frames(media, name) if media and name == 'video.mp4' else []
    _frame_analyses = []
    for _frame in _frames:
        _analysis = vision_analyze(_frame, 'frame.jpg')
        if _analysis:
            _frame_analyses.append(_analysis)
    _kind = 'image' if name == 'channel-image.jpg' else ('video' if name == 'video.mp4' else 'media')
    brief = build_evidence(
        kind=_kind, caption=caption, ocr_text=image_text,
        visual_analysis=image_analysis, transcript=transcript,
        frame_analyses=_frame_analyses,
        image_bytes=media if _kind == 'image' else None,
        frame_bytes=_frames)
    source = brief['prompt_block']
    _fallback = caption or image_text or image_analysis or 'آموزش منتشرشده در کانال Base Forexin'
    source += '\n\n' + _fallback
    if image_analysis and image_analysis not in source:
        source += '\n\nتحلیل بصری آموزشی:\n' + image_analysis
    if not transcript and not caption and not image_text: return 'no-text'
    article = make_article(source, transcript, brief)
    if not article: raise RetryableIntakeError('article generation returned no draft')
    slug = slugify(article.get('slug'))
    audio = make_audio(article.get('podcast_script', ''))
    reel_audio = make_audio(article.get('reel_script') or article.get('podcast_script', ''))
    # Generated assets stay in a private review area until the admin approves.
    audio_url = ''
    preview_audio_path = ''
    if audio:
        preview_audio_path = 'content-control/previews/' + slug + '.mp3'
        gh_put(preview_audio_path, audio, 'Store podcast preview: ' + slug, DRAFT_REPO, binary=True, token=STAGING_PAT)
    package = make_package(article, source_link, source, transcript or image_text, audio_url)
    attach_evidence(package, brief)
    package.setdefault('review', {})['required'] = True
    package['review']['state'] = 'waiting_for_telegram_review'
    package['review']['preview_audio_path'] = preview_audio_path
    reel_url = ''
    reel = None
    reel_cover = None
    if media and name == 'channel-image.jpg' and reel_audio:
        _hooks = (package.get('short_video') or {}).get('hooks') or []
        reel = render_image_reel(media, reel_audio, (package.get('short_video') or {}).get('script') or article.get('reel_script') or article.get('podcast_script', ''), title=article.get('title', ''), hook=(_hooks[0] if _hooks else ''))
        if reel:
            reel_path = 'content-control/previews/' + slug + '.mp4'
            gh_put(reel_path, reel, 'Render educational reel: ' + slug, DRAFT_REPO, binary=True, token=STAGING_PAT)
            package.setdefault('short_video', {})['status'] = 'rendered'
            package['short_video']['preview_path'] = reel_path
            package['short_video']['format'] = 'mp4'
            package['short_video']['aspect_ratio'] = '9:16'
            package['short_video']['safe_frame'] = '720x1280 subtitle lower-middle 55-70% height, bottom UI zone clear'
            package['short_video']['structure'] = 'hook cover slide first, user image, tip slides, CTA last slide'
            package['short_video']['cover_text'] = article.get('title', '')
        try:
            reel_cover = render_cover_image(title=article.get('title', ''),
                                            hook=(_hooks[0] if _hooks else ''))
        except Exception:
            reel_cover = None
        if reel_cover:
            _cover_path = 'content-control/previews/' + slug + '-reel-cover.jpg'
            gh_put(_cover_path, reel_cover, 'Store reel cover preview: ' + slug, DRAFT_REPO, binary=True, token=STAGING_PAT)
            package.setdefault('short_video', {})['cover_preview_path'] = _cover_path
    if media and name == 'channel-image.jpg':
        media_path = 'content-control/previews/media/' + __import__('hashlib').sha256(media).hexdigest()[:20] + '.jpg'
        compact = compact_image(media)
        gh_put(media_path, compact, 'Store compact Base image preview: ' + slug, DRAFT_REPO, binary=True, token=STAGING_PAT)
        package.setdefault('source', {})['type'] = 'channel-image-ocr'
        package['source']['preview_path'] = media_path
        package['source']['ocr_text'] = image_text[:12000]
        package['source']['image_analysis'] = image_analysis[:8000]
    # Generate a real cover only when the source itself has no brand logo.
    generated_cover = None
    if brief.get('has_brand_logo'):
        package.setdefault('visuals', {})['status'] = 'user_media_with_brand_logo'
    try:
        if brief.get('has_brand_logo'):
            raise RuntimeError('source already carries brand logo; skip fresh cover')
        import cover_generator as _cover_gen
        _cover_hook = (((package.get('short_video') or {}).get('hooks') or [''])[0]
                       if isinstance(package.get('short_video'), dict) else '')
        generated_cover, _cover_provider = _cover_gen.generate_cover(
            article.get('title', ''), '', _cover_hook)
        if generated_cover:
            _cover_path = 'content-control/previews/' + slug + '-cover.jpg'
            gh_put(_cover_path, generated_cover, 'Generate private cover: ' + slug, DRAFT_REPO, binary=True, token=STAGING_PAT)
            package.setdefault('visuals', {})['cover_path'] = _cover_path
            package['visuals']['status'] = 'generated_private_review'
            package['visuals']['generation'] = {'provider': _cover_provider, 'approved_by': None, 'approved_at': None}
            package['visuals']['cover_verified'] = True
    except Exception as _cover_exc:
        if not brief.get('has_brand_logo'):
            print('cover-generation-failed:', safe_error(_cover_exc))
        generated_cover = None
    # Real per-platform variants from the user's own image (or the fresh
    # cover when the post had no image). Logo-aware: never a second logo.
    platform_rendered = {}
    _platform_source = media if name == 'channel-image.jpg' else (generated_cover or (_frames[0] if _frames else None))
    if _platform_source:
        try:
            from platform_assets import render_platform_set as _render_platform_set
            _has_logo = bool(brief.get('has_brand_logo')) if _platform_source is media else False
            platform_rendered = _render_platform_set(_platform_source, source_has_logo=_has_logo)
        except Exception:
            platform_rendered = {}
    if platform_rendered:
        _platform_files = {}
        for _pname, _pdata in platform_rendered.items():
            _ppath = 'content-control/previews/' + slug + '-platform-' + _pname + '.jpg'
            try:
                gh_put(_ppath, _pdata, 'Store platform variant: ' + slug + ' ' + _pname,
                       DRAFT_REPO, binary=True, token=STAGING_PAT)
                _platform_files[_pname] = _ppath
            except Exception:
                continue
        if _platform_files:
            package.setdefault('visuals', {})['platform_files'] = _platform_files
    score_package(package)
    save_package(package, lambda path: gh_text(path, DRAFT_REPO, STAGING_PAT),
                 lambda path, value, message: put_json(path, value, message, DRAFT_REPO, STAGING_PAT))
    if reel_cover:
        tg_upload('sendPhoto', 'photo', slug + '-reel-cover.jpg', reel_cover,
                  CONTENT_ADMIN_CHAT_ID, '🎬 کاور ریلز (عنوان و قلاب) — هنوز منتشر نشده است')
    for _pname, _pdata in (platform_rendered or {}).items():
        tg_upload('sendPhoto', 'photo', slug + '-platform-' + _pname + '.jpg', _pdata,
                  CONTENT_ADMIN_CHAT_ID, '🖼 خروجی پلتفرمی ' + _pname + ' — هنوز منتشر نشده است')
    preview_package(CONTENT_ADMIN_CHAT_ID, package, article, audio, reel, generated_cover or (media if name == 'channel-image.jpg' else None))
    return 'preview-ready:' + slug + (':audio' if audio else ':text-only') + ':awaiting-approval'


def _private_queue_fetch(path):
    if path != private_intake_queue.QUEUE_PATH:
        raise ValueError('unexpected private queue path')
    url = 'https://api.github.com/repos/' + EXPECTED_DRAFT_REPO + '/contents/' + path
    try:
        raw = http(url, headers={'Authorization': 'Bearer ' + STAGING_PAT,
                                'Accept': 'application/vnd.github+json',
                                'User-Agent': 'ForexinContentAgent'}, timeout=30)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return ''
        raise RuntimeError(f'private queue fetch failed (HTTP {exc.code})') from None
    except Exception:
        raise RuntimeError('private queue fetch failed') from None
    try:
        item = json.loads(raw)
        if item.get('encoding') != 'base64' or not isinstance(item.get('content'), str):
            raise ValueError('missing base64 content')
        content = ''.join(item['content'].split())
        return base64.b64decode(content, validate=True).decode('utf-8')
    except Exception:
        raise RuntimeError('private queue response is invalid') from None


def _private_queue_put(path, value, message):
    if path != private_intake_queue.QUEUE_PATH:
        raise ValueError('unexpected private queue path')
    put_json(path, value, message, EXPECTED_DRAFT_REPO, STAGING_PAT)


def _process_private_queue_job(job):
    update = job.get('update') or {}
    if job.get('kind') == 'private_message':
        message = update.get('message') or {}
        if not is_content_admin(message.get('chat', {}).get('id')):
            return 'private-message-ignored'
        processed = process_private_upload(
            message, ({'mode': 'trade-report'} if message.get('trade_report_mode') else {}),
            file_bytes, transcribe, make_article,
            lambda path: gh_text(path, EXPECTED_DRAFT_REPO, STAGING_PAT),
            lambda path, value, text: put_json(path, value, text, EXPECTED_DRAFT_REPO, STAGING_PAT),
            tg_send, MAIN_MENU,
            lambda path, data, text: gh_put(path, data, text, EXPECTED_DRAFT_REPO,
                                            binary=True, token=STAGING_PAT),
            vision_analyze, None, None, make_audio, render_image_reel,
            tg_upload, preview_package, request_id=job.get('update_id'))
        return 'private-intake-processed' if processed else 'private-intake-ignored'
    if job.get('kind') == 'channel_post':
        post = update.get('channel_post')
        return handle_post(post) if post else 'channel-post-ignored'
    return 'unknown-private-intake-kind'


def _private_queue_worker():
    try:
        PRIVATE_QUEUE_WAKE.clear()
        try:
            with PRIVATE_QUEUE_WRITE_LOCK:
                interrupted = private_intake_queue.recover_interrupted(
                    _private_queue_fetch, _private_queue_put)
        except Exception as exc:
            print('private-queue-recovery-failed:', safe_error(exc))
            return
        for item in interrupted:
            tg_send(CONTENT_ADMIN_CHAT_ID,
                    '⚠️ پردازش خصوصی نیمه‌تمام و قرنطینه شد؛ برای جلوگیری از تکرار، خودکار اجرا نمی‌شود. '
                    'پیش‌نویس مخزن خصوصی را بررسی کنید و در صورت نیاز پیام را دوباره بفرستید. شناسه: '
                    + str(item.get('update_id', 'نامشخص')))

        while True:
            if PRIVATE_QUEUE_STOP.is_set():
                break
            try:
                with PRIVATE_QUEUE_WRITE_LOCK:
                    if PRIVATE_QUEUE_STOP.is_set():
                        break
                    job = private_intake_queue.claim_next(
                        _private_queue_fetch, _private_queue_put)
            except Exception as exc:
                print('private-queue-claim-failed:', safe_error(exc))
                PRIVATE_QUEUE_WAKE.wait(timeout=10)
                PRIVATE_QUEUE_WAKE.clear()
                continue
            if job is not None:
                try:
                    result = _process_private_queue_job(job)
                except TelegramUploadOutcomeUnknownError as exc:
                    try:
                        with PRIVATE_QUEUE_WRITE_LOCK:
                            quarantined = private_intake_queue.quarantine(
                                job.get('update_id'), safe_error(exc),
                                _private_queue_fetch, _private_queue_put)
                    except Exception as persist_exc:
                        print('private-queue-quarantine-failed:', safe_error(persist_exc))
                        break
                    if quarantined:
                        tg_send(CONTENT_ADMIN_CHAT_ID,
                                '⚠️ نتیجه ارسال رسانهٔ پیش‌نمایش در تلگرام نامشخص است؛ برای جلوگیری از ارسال تکراری، '
                                'پردازش خودکار قرنطینه شد. پیش‌نویس خصوصی و پیام‌های مدیر را بررسی کنید. شناسه: '
                                + str(job.get('update_id', 'نامشخص')))
                    continue
                except Exception as exc:
                    try:
                        with PRIVATE_QUEUE_WRITE_LOCK:
                            failed = private_intake_queue.fail(
                                job.get('update_id'), safe_error(exc),
                                _private_queue_fetch, _private_queue_put)
                    except Exception as persist_exc:
                        print('private-queue-failure-state-save-failed:', safe_error(persist_exc))
                        break
                    if failed and failed.get('status') == 'failed':
                        tg_send(CONTENT_ADMIN_CHAT_ID,
                                '⚠️ پردازش خصوصی پس از چند تلاش ناموفق متوقف شد؛ هیچ محتوایی منتشر نشده است. '
                                'شناسه: ' + str(job.get('update_id', 'نامشخص')))
                    continue
                try:
                    with PRIVATE_QUEUE_WRITE_LOCK:
                        private_intake_queue.complete(
                            job.get('update_id'), result,
                            _private_queue_fetch, _private_queue_put)
                except Exception as exc:
                    # The operation may already have created a private draft;
                    # leave it processing so the next run quarantines it.
                    print('private-queue-completion-unknown:', safe_error(exc))
                    break
                continue

            try:
                with PRIVATE_QUEUE_WRITE_LOCK:
                    delay = private_intake_queue.seconds_until_next_retry(_private_queue_fetch)
            except Exception as exc:
                print('private-queue-schedule-failed:', safe_error(exc))
                break
            if delay is None:
                if PRIVATE_QUEUE_WAKE.is_set():
                    PRIVATE_QUEUE_WAKE.clear()
                    continue
                break
            PRIVATE_QUEUE_WAKE.wait(timeout=max(1, min(float(delay), 60)))
            PRIVATE_QUEUE_WAKE.clear()
    finally:
        PRIVATE_QUEUE_WORKER_DONE.set()
        PRIVATE_QUEUE_WORKER_LOCK.release()
        if PRIVATE_QUEUE_WAKE.is_set() and not PRIVATE_QUEUE_STOP.is_set():
            start_private_queue_worker()


def start_private_queue_worker():
    if PRIVATE_QUEUE_STOP.is_set():
        return False
    PRIVATE_QUEUE_WAKE.set()
    if not PRIVATE_QUEUE_WORKER_LOCK.acquire(blocking=False):
        return False
    PRIVATE_QUEUE_WORKER_DONE.clear()
    threading.Thread(target=_private_queue_worker,
                     name='private-content-queue-worker', daemon=True).start()
    return True


def process_once(updates_override=None):
    st = state_load(); offset = int(st.get('offset', 0))
    if updates_override is None:
        try:
            # Keep a short long-poll so a scheduled runner can receive new
            # messages promptly instead of checking Telegram only once per run.
            updates = tg('getUpdates', {'offset': offset + 1, 'timeout': 3, 'allowed_updates': json.dumps(['message', 'callback_query', 'channel_post'])}).get('result', [])
        except Exception as exc:
            print('telegram-poll-failed:', safe_error(exc))
            return
    else:
        updates = list(updates_override or [])
    results = []
    queued_intake = False
    for u in sorted(updates, key=update_priority):
        uid = int(u.get('update_id', 0))
        if str(uid) in st.get('seen', []):
            results.append('duplicate-skipped')
            continue
        st.setdefault('seen', []).append(str(uid))
        st['offset'] = max(int(st.get('offset', 0)), uid)
        msg = u.get('message') or {}
        if msg and msg.get('chat', {}).get('type') == 'private':
            text = (msg.get('text') or '').strip().lower()
            if text == '/help':
                tg_send(msg['chat']['id'], HELP_TEXT)
                tg_send(msg['chat']['id'], 'یکی از گزینه‌های زیر را انتخاب کنید:', MAIN_MENU)
                results.append('private-help')
                continue
            if text == '/start':
                tg_send(msg['chat']['id'], '🦁 پنل عملیاتی Forexin فعال است.\n\n📥 متن، عکس، فیلم، صوت یا PDF را همین‌جا بفرستید یا از کانال Base دریافت می‌شود.\n📝 پیش‌نمایش کامل (متن، کپشن پلتفرم‌ها، صوت و ریلز) همین‌جا برای بررسی شما ارسال می‌شود.\n✅ بدون تأیید شما هیچ‌چیز در سایت یا کانال منتشر نمی‌شود.')
                tg_send(msg['chat']['id'], 'یکی از گزینه‌های زیر را انتخاب کنید:', MAIN_MENU)
                results.append('private-start')
                continue
            chat_id = msg['chat']['id']
            if not is_content_admin(chat_id):
                tg_send(chat_id, '⛔ دریافت محتوا و مشاهده پیش‌نویس‌ها فقط برای مدیر مجاز است.', MAIN_MENU)
                results.append('private-unauthorized')
                continue
            if text == '/status':
                tg_send(msg['chat']['id'], '✅ کارخانه محتوا فعال است و حداکثر هر ۵ دقیقه کانال Base را بررسی می‌کند.')
                results.append('private-status')
                continue
            if text in ('/control', '/drafts'):
                index = load_index(lambda path: gh_text(path, DRAFT_REPO, STAGING_PAT))
                if text == '/control':
                    tg_send(msg['chat']['id'], summary(index))
                else:
                    rows = index[:8]
                    if rows:
                        lines = ['📝 آخرین پیش‌نویس‌ها:'] + [
                            f"• {x.get('title','بدون عنوان')} | {x.get('status','draft')} | امتیاز {x.get('score',0)}\n"
                            f"🔒 ذخیره خصوصی | شناسه {x.get('id','')}"
                            for x in rows]
                        tg_send(msg['chat']['id'], '\n'.join(lines))
                    else:
                        tg_send(msg['chat']['id'], '📝 هنوز بسته محتوایی ثبت نشده است.')
                results.append('private-control')
                continue
            chat_id = msg['chat']['id']
            with PRIVATE_QUEUE_WRITE_LOCK:
                _pending_mode = intake_state(st, chat_id)
                if _pending_mode == 'trade-report' and msg.get('photo'):
                    u = json.loads(json.dumps(u))
                    u.setdefault('message', {})['trade_report_mode'] = True
                    intake_state(st, chat_id, '')
                created = private_intake_queue.enqueue(
                    u, 'private_message', _private_queue_fetch, _private_queue_put)
            if created:
                tg_send(chat_id, '⏳ پیام به صف خصوصی پایدار ثبت شد؛ پس از پردازش پاسخ نهایی همین‌جا ارسال می‌شود.', MAIN_MENU)
            results.append('private-intake-queued')
            queued_intake = True
            continue
        callback = u.get('callback_query')
        if callback:
            # Stop Telegram's loading spinner immediately, before any GitHub
            # API or LLM work is performed for the selected action.
            try:
                tg('answerCallbackQuery', {'callback_query_id': callback.get('id', '')})
            except Exception:
                pass
            chat_id = callback.get('message', {}).get('chat', {}).get('id')
            callback_chat = callback.get('message', {}).get('chat', {})
            callback_user_id = callback.get('from', {}).get('id')
            data = callback.get('data', '')
            if (callback_chat.get('type') != 'private'
                    or not is_content_admin(chat_id)
                    or str(callback_user_id or '') != str(chat_id or '')):
                tg_send(chat_id, '⛔ این ربات و پیش‌نویس‌های خصوصی فقط برای مدیر مجاز است.', MAIN_MENU)
                results.append('callback-unauthorized')
                continue
            # Give the admin visible feedback immediately; the selected report
            # may still need GitHub/RSS work below.
            if data not in ('main', 'help', 'button-guide', 'commands', 'intake-text', 'intake-image', 'intake-video', 'intake-audio', 'intake-document'):
                tg_send(chat_id, '⏳ درخواست دریافت شد؛ پاسخ در حال آماده‌سازی است...')
            if data == 'intake-trade':
                intake_state(st, chat_id, 'trade-report')
                state_save(st)
                tg_send(chat_id, '📊 حالت گزارش معامله فعال شد.\n\nعکس نمودار TradingView را همین‌جا ارسال کنید و در کپشن عکس، سطوح قطعی را بنویسید؛ مثلاً:\nورود: 3,657.901 حد ضرر: 3,666.091 هدف: 3,584.258\n\nاعداد شما همیشه بر خوانش تصویر اولویت دارند و هیچ عددی حدس زده نمی‌شود. کپشن آماده فقط همین‌جا برای بازبینی تحویل داده می‌شود و منتشر نمی‌شود.', INTAKE_MENU)
                results.append('callback-intake-trade')
                continue
            if data in ('dashboard', 'hub'):
                _idx = load_index(lambda path: gh_text(path, SITE_REPO))
                tg_send(chat_id, dashboard_text(_idx, len(st.get('failures', []))), MAIN_MENU)
            elif data == 'intake':
                tg_send(chat_id, '📥 دریافت محتوا\n\nیکی از نوع‌های زیر را انتخاب کنید و فایل/متن را همین‌جا ارسال کنید. پردازش در صف خصوصی انجام می‌شود و پیش‌نمایش برای تأیید شما می‌آید.', INTAKE_MENU)
            elif data == 'platforms':
                tg_send(chat_id, platform_status_text(), MAIN_MENU)
            elif data == 'quality-panel':
                tg_send(chat_id, quality_report(load_index(lambda path: gh_text(path, SITE_REPO))), QUALITY_MENU)
            elif data == 'quality-blocked':
                rows = load_index(lambda path: gh_text(path, SITE_REPO))
                low = [x for x in rows if int(x.get('score') or 0) < 90][:10]
                if not low:
                    tg_send(chat_id, '✅ فعلاً مورد کم‌امتیاز یا مسدودشده‌ای در فهرست خلاصه وجود ندارد.', QUALITY_MENU)
                else:
                    lines = ['🚫 موارد نیازمند کنترل بیشتر:']
                    lines.extend(f"• {x.get('title', 'بدون عنوان')} | امتیاز {x.get('score', 0)} | {x.get('status', 'draft')}" for x in low)
                    tg_send(chat_id, '\n'.join(lines), QUALITY_MENU)
            elif data == 'ops-panel':
                tg_send(chat_id, '🧭 پنل عملیاتی\n\nتحقیق عمومی، تحلیل رقبا، تقویم محتوا، رشد قانونی، صف انتشار، آرشیو و تحلیل عملکرد از این بخش مدیریت می‌شوند.\n\n⚠️ مشتری‌یابی با پیام خصوصی یا استخراج اعضای رقبا فعال نیست؛ فقط جذب اختیاری و مبتنی بر محتوای عمومی مجاز است.', OPERATIONS_MENU)
            elif data == 'control':
                tg_send(chat_id, summary(load_index(lambda path: gh_text(path, SITE_REPO))), MAIN_MENU)
            elif data == 'button-guide':
                tg_send(chat_id, BUTTON_GUIDE, MAIN_MENU)
            elif data == 'help':
                tg_send(chat_id, HELP_TEXT, MAIN_MENU)
            elif data == 'commands':
                tg_send(chat_id, '📋 دستورات سریع کارخانه محتوا\n\nاز این بخش می‌توانید نوع ورودی و گزارش موردنظر را سریع انتخاب کنید.\n\nفرمان‌های متنی: /start  /status  /control  /drafts  /help', COMMANDS_MENU)
            elif data == 'main':
                tg_send(chat_id, 'منوی اصلی:', MAIN_MENU)
            elif data == 'drafts':
                rows = load_index(lambda path: gh_text(path, SITE_REPO))[:8]
                if not rows:
                    tg_send(chat_id, '📝 هنوز پیش‌نویسی ثبت نشده است.', MAIN_MENU)
                else:
                    tg_send(chat_id, '📝 آخرین پیش‌نویس‌ها:', MAIN_MENU)
                    for row in rows:
                        text_out = (f"• {row.get('title','بدون عنوان')}\nوضعیت: {row.get('status','draft')} | امتیاز: {row.get('score',0)}\n"
                                    f"🔒 پیش‌نویس خصوصی | شناسه {row.get('id','')}")
                        tg_send(chat_id, text_out, draft_keyboard(row, is_content_admin(chat_id)))
            elif data.startswith(('view:', 'approve:', 'reject:')):
                action, package_id = data.split(':', 1)
                raw = gh_text(draft_path(package_id), SITE_REPO)
                try:
                    package = json.loads(raw)
                except Exception:
                    package = None
                if not package:
                    tg_send(chat_id, '⚠️ پیش‌نویس پیدا نشد یا قابل خواندن نیست.', MAIN_MENU)
                elif action == 'view':
                    article = package.get('article', {})
                    text_out = ('👁 پیش‌نمایش پیش‌نویس\n\n' + str(article.get('title', 'بدون عنوان')) + '\n\n' +
                                str(article.get('description', '')) + '\n\n' +
                                'کلمات کلیدی: ' + ', '.join(map(str, article.get('keywords', []))) + '\n\n' +
                                'وضعیت: ' + str(package.get('status', 'draft')) + '\n' +
                                'کاورها: ' + str(len(package.get('visuals', {}).get('assets', {}))) + ' قالب آماده تولید\n' +
                                'وضعیت کاور: ' + str(package.get('visuals', {}).get('status', 'pending')) + '\n\n' +
                                '🔒 فایل‌ها و متن کامل در مخزن خصوصی هستند؛ هنوز منتشر نشده‌اند.')
                    tg_send(chat_id, text_out[:3900], draft_keyboard({'id': package_id, 'status': package.get('status')}, is_content_admin(chat_id)))
                elif package.get('status') == 'published':
                    tg_send(chat_id, 'ℹ️ این بسته قبلاً به‌عنوان منتشرشده ثبت شده است؛ در حالت تحویل دستی، ربات چیزی را خودکار منتشر نمی‌کند. همه خروجی‌ها در همین گفت‌وگوی خصوصی قابل دریافت‌اند.', MAIN_MENU)
                elif action == 'reject':
                    if package.get('status') == 'approved':
                        tg_send(chat_id, '⛔ این بسته بررسی‌شده ثبت شده است؛ برای جلوگیری از وضعیت مبهم، اینجا قابل رد نیست.', MAIN_MENU)
                    else:
                        package = set_status(package, 'rejected', str(chat_id))
                        save_private_package(package)
                        tg_send(chat_id, '✅ پیش‌نویس رد شد و فقط در مخزن خصوصی باقی ماند.', MAIN_MENU)
                elif package.get('status') == 'rejected':
                    tg_send(chat_id, '⛔ این پیش‌نویس قبلاً رد شده است و قابل تأیید نیست.', MAIN_MENU)
                else:
                    try:
                        assets = _verify_private_assets(package)
                        score_package(package)
                        if not quality_gate_passed(package):
                            save_private_package(package)
                            raise ValueError('quality gate incomplete or blocked after private asset verification')
                        if package.get('status') != 'approved':
                            package = set_status(package, 'approved', str(chat_id))
                        package.setdefault('publishing', {})['manual_delivery_only'] = True
                        package.setdefault('review', {})['state'] = 'reviewed_delivered_in_private_chat'
                        save_private_package(package)
                    except ValueError as exc:
                        tg_send(chat_id, '⛔ ثبت بررسی متوقف شد؛ کنترل کیفیت یا رسانهٔ خصوصی ناموفق بود.\n' +
                                str(package.get('quality', {}).get('audit', {}).get('warnings', [])), MAIN_MENU)
                        continue
                    except Exception as exc:
                        try:
                            save_private_package(package)
                        except Exception:
                            pass
                        tg_send(chat_id, '⚠️ ثبت بررسی کامل نشد. نوع خطا: ' + safe_error(exc) +
                                '\nهیچ انتشار خودکاری انجام نشده است؛ خروجی‌ها در همین گفت‌وگو باقی می‌مانند.', MAIN_MENU)
                        continue
                    tg_send(chat_id, '✅ بررسی شد و در حالت تحویل دستی ثبت گردید.\nربات هیچ‌چیز را در سایت، کانال یا شبکه‌های اجتماعی منتشر نکرده است. متن، کپشن‌ها، عکس، صوت و فیلم همین‌جا در گفت‌وگوی خصوصی تحویل داده شده‌اند؛ انتشار با خودتان است.', MAIN_MENU)
            elif data == 'status':
                # Real Base-channel check (admin rule): drain the durable
                # private queue NOW (this processes any queued channel_post
                # immediately via handle_post) and report the true state.
                # Telegram only delivers NEW channel posts as updates — old
                # history cannot be fetched — so "nothing new" is reported
                # honestly instead of a fake promise.
                _checked = 0
                _queue_note = ''
                try:
                    start_private_queue_worker()
                    _deadline = time.monotonic() + 20
                    while time.monotonic() < _deadline:
                        with PRIVATE_QUEUE_WRITE_LOCK:
                            _pending = private_intake_queue.claim_next(
                                _private_queue_fetch, _private_queue_put,
                                force_due=True)
                        if _pending is None:
                            break
                        _checked += 1
                        try:
                            _result = _process_private_queue_job(_pending)
                        except Exception:
                            _result = 'failed'
                        try:
                            with PRIVATE_QUEUE_WRITE_LOCK:
                                if _result == 'failed':
                                    private_intake_queue.fail(
                                        _pending.get('update_id'), 'manual channel check failed',
                                        _private_queue_fetch, _private_queue_put)
                                else:
                                    private_intake_queue.complete(
                                        _pending.get('update_id'), _result,
                                        _private_queue_fetch, _private_queue_put)
                        except Exception:
                            break
                except Exception:
                    _queue_note = '\n⚠️ بررسی صف خصوصی در این لحظه ممکن نشد؛ دوباره تلاش کنید.'
                _idx = load_index(lambda path: gh_text(path, SITE_REPO))
                _waiting = sum(1 for x in _idx if x.get('status') in ('waiting_for_approval', 'draft', 'draft_ready', 'received'))
                if _checked:
                    _head = f'🔄 بررسی کانال Base انجام شد؛ {_checked} مورد از صف خصوصی همین حالا پردازش شد.'
                else:
                    _head = '🔄 بررسی کانال Base انجام شد؛ پست تازه‌ای از کانال در صف نبود.'
                tg_send(chat_id,
                        f'{_head}\n\n'
                        f'📥 پیش‌نویس‌های منتظر بررسی شما: {_waiting}\n'
                        f'کل بسته‌های ثبت‌شده: {len(_idx)}\n'
                        'نکته: تلگرام فقط پست‌های تازهٔ کانال را به ربات می‌رساند؛ '
                        'برای خواندن آرشیو قدیمی از «📖 بازخوانی آرشیو کانال» استفاده کنید.'
                        f'{_queue_note}', MAIN_MENU)
            elif data == 'storage-status':
                tg_send(chat_id, (f'🔐 فضای خصوصی پیش‌نویس‌ها\n\nمخزن: {DRAFT_REPO}\n'
                                  f"توکن staging: {'✅ تنظیم شده' if STAGING_PAT else '❌ تنظیم نشده'}\n"
                                  'پیش‌نویس‌ها تا تأیید انسانی عمومی نمی‌شوند.'), CONTROL_MENU)
            elif data == 'health':
                tg_send(chat_id, '⏱ بررسی سلامت سایت و سرویس‌ها شروع شد؛ نتیجه تا چند لحظه دیگر ارسال می‌شود.', CONTROL_MENU)
                threading.Thread(
                    target=lambda: tg_send(chat_id, health_report(st), CONTROL_MENU),
                    name='health-check-report', daemon=True
                ).start()
            elif data == 'errors':
                failures = st.get('failures', [])
                if not failures:
                    tg_send(chat_id, '🔁 صف خطا خالی است.', CONTROL_MENU)
                else:
                    lines = ['🔁 آخرین خطاهای قابل بررسی:']
                    lines.extend(f"• {x.get('at','')} | update {x.get('update_id','')}\n  {x.get('error','')}" for x in failures[:8])
                    tg_send(chat_id, '\n'.join(lines), CONTROL_MENU)
            elif data in ('publishing', 'visual-assets', 'analytics', 'github-app'):
                index = load_index(lambda path: gh_text(path, SITE_REPO))
                if data == 'publishing':
                    report = build_publish_queue(index)
                    put_json('content-control/publishing-queue.json', report, 'Update safe publishing queue', DRAFT_REPO)
                    tg_send(chat_id, f"🧾 صف تحویل دستی\n\nموارد آماده بررسی: {len(report['items'])}\nحالت فعلی: تحویل دستی — ربات چیزی را منتشر نمی‌کند\nانتشار خودکار سایت، کانال و شبکه‌های اجتماعی: خاموش\n\nهمه خروجی‌ها در همین گفت‌وگوی خصوصی تحویل داده می‌شوند؛ انتشار نهایی با خودتان است.", CONTROL_MENU)
                elif data == 'visual-assets':
                    report = build_asset_jobs(index)
                    put_json('content-control/visual-asset-jobs.json', report, 'Update visual asset jobs', DRAFT_REPO)
                    tg_send(chat_id, f"🎨 صف دارایی بصری\n\nتعداد بسته‌های آماده: {len(report['jobs'])}\nوضعیت: مانیفست و پرامپت آماده\nتولید واقعی فایل: در انتظار اتصال Canva یا سرویس تصویر\n\nهیچ تصویر بدون تأیید مدیر منتشر نمی‌شود.", CONTROL_MENU)
                elif data == 'analytics':
                    report = build_analytics_report(index)
                    put_json('content-control/analytics.json', report, 'Update content analytics report', DRAFT_REPO)
                    tg_send(chat_id, f"📊 تحلیل عملکرد محتوا\n\nکل بسته‌ها: {report['total_packages']}\nمیانگین امتیاز کیفیت: {report['average_quality_score']}\nوضعیت‌ها: {report['by_status']}\n\n{report['next_action']}", CONTROL_MENU)
                else:
                    report = github_app_readiness()
                    put_json('content-control/github-app-readiness.json', report, 'Update GitHub App readiness', DRAFT_REPO)
                    tg_send(chat_id, f"🔐 آمادگی GitHub App\n\nوضعیت: {'آماده' if report['ready'] else 'نیازمند تنظیم'}\nAPP ID: {'✅' if report['checks']['GITHUB_APP_ID'] else '❌'}\nPrivate Key: {'✅' if report['checks']['GITHUB_APP_PRIVATE_KEY'] else '❌'}\nInstallation ID: {'✅' if report['checks']['GITHUB_APP_INSTALLATION_ID'] else '❌'}\n\n{report['note']}", CONTROL_MENU)
            elif data in ('intake', 'document', 'media', 'image', 'intake-text', 'intake-image', 'intake-video', 'intake-audio', 'intake-document'):
                prompts = {
                    'intake-text': '📝 متن آموزشی را همین‌جا به‌صورت پیام ارسال کنید.',
                    'intake-image': '🖼 عکس آموزشی را همین‌جا ارسال کنید؛ نوشته داخل عکس هم خوانده و تحلیل می‌شود.',
                    'intake-video': '🎬 فیلم آموزشی را همین‌جا ارسال کنید؛ گفتار آن به متن تبدیل می‌شود.',
                    'intake-audio': '🎙 فایل صوتی یا Voice را همین‌جا ارسال کنید؛ متن، مقاله، پادکست و کپشن ساخته می‌شود.',
                    'intake-document': '📄 فایل PDF یا Word را همین‌جا ارسال کنید تا متن آن استخراج و به بسته محتوا تبدیل شود.',
                }
                prompt = prompts.get(data, '📥 عکس، فیلم، صوت، PDF، Word یا متن آموزشی را همین‌جا ارسال کنید.')
                tg_send(chat_id, prompt + '\n\n⏳ پس از دریافت، مقاله، قلاب، کپشن پلتفرم‌ها، هشتگ، صوت و در صورت امکان ریلز در همین ربات برای بررسی ارسال می‌شود.', MAIN_MENU)
            elif data in ('research', 'calendar'):
                index = load_index(lambda path: gh_text(path, SITE_REPO))
                if data == 'research':
                    report = live_research(index)
                    put_json('content-control/research.json', report, 'Update live content research', DRAFT_REPO)
                    lines = ['🔎 تحقیق زنده و ایده‌های تولید محتوا:']
                    lines.extend(f"{i + 1}. {x['title']}\n   منبع: {x['source_url']}" for i, x in enumerate(report['items'][:5]))
                    if not report['items']:
                        lines.append('فعلاً منبع عمومی جدیدی دریافت نشد؛ ایده‌های داخلی همچنان در فایل تحقیق ذخیره شده‌اند.')
                    lines.append('\n⚠️ منابع فقط برای تحقیق هستند؛ قبل از انتشار باید بررسی و بازنویسی شوند و سیگنال یا تضمین سود نیستند.')
                    tg_send(chat_id, '\n'.join(lines), CONTROL_MENU)
                else:
                    calendar = build_calendar(index)
                    put_json('content-control/calendar.json', calendar, 'Update weekly content calendar', DRAFT_REPO)
                    lines = ['📅 تقویم محتوایی هفتگی:']
                    lines.extend(f"• {x['day']}: {x['format']}\n  {x['title']}" for x in calendar['entries'])
                    tg_send(chat_id, '\n'.join(lines), CONTROL_MENU)
            elif data == 'competitors':
                config = {}
                raw = gh_text('competitors.json', SELF_REPO)
                try:
                    config = json.loads(raw) if raw else {}
                except Exception:
                    config = {}
                report = competitor_report(config)
                put_json('content-control/competitors-report.json', report, 'Update competitor research report', DRAFT_REPO)
                if not report['competitors']:
                    discovered = discover_competitors()
                    put_json('content-control/discovered-competitors.json', discovered, 'Update discovered public competitors', DRAFT_REPO)
                    if discovered['candidates']:
                        names = '\n'.join('• ' + x['name'] + ' (' + str(len(x['queries'])) + ' موضوع)' for x in discovered['candidates'][:8])
                        tg_send(chat_id, '👥 فهرست اولیه منابع عمومی پیدا شد:\n\n' + names + '\n\nاین‌ها هنوز رقیب تأییدشده نیستند؛ برای جلوگیری از خطا، ابتدا بررسی انسانی لازم است.', CONTROL_MENU)
                    else:
                        tg_send(chat_id, '👥 فهرست رقبا هنوز تنظیم نشده و منبع عمومی قابل‌اعتمادی پیدا نشد. نام ۳ تا ۵ رقیب یا عبارت جست‌وجوی آن‌ها را در competitors.json وارد کنید.', CONTROL_MENU)
                else:
                    lines = ['👥 گزارش تحلیل رقبا:']
                    lines.extend(f"• {x['name']} ({x['platform']}): {len(x['items'])} مورد عمومی\n  فرصت: {x['content_gap_prompt']}" for x in report['competitors'])
                    lines.append('\n⚠️ این گزارش برای تحقیق است و هیچ محتوایی را کپی یا خودکار منتشر نمی‌کند.')
                    tg_send(chat_id, '\n'.join(lines), CONTROL_MENU)
            elif data == 'growth':
                plan = growth_plan()
                put_json('content-control/audience-growth-plan.json', plan, 'Update compliant audience growth plan', DRAFT_REPO)
                lines = ['📣 برنامه رشد قانونی مخاطب:', '']
                lines.extend('• ' + x['channel'] + ': ' + x['action'] for x in plan['actions'])
                lines.append('\n⚠️ ' + plan['disclaimer'])
                tg_send(chat_id, '\n'.join(lines), CONTROL_MENU)
            elif data in ('archive', 'knowledge'):
                path = 'content-control/archive/index.json' if data == 'archive' else 'content-control/knowledge/index.json'
                try:
                    records = json.loads(gh_text(path, SITE_REPO) or '[]')
                except Exception:
                    records = []
                if data == 'archive':
                    usable = sum(1 for x in records if x.get('status') in ('approved', 'published'))
                    tg_send(chat_id, f'🗂 آرشیو مرکزی\n\nتعداد بسته‌ها: {len(records)}\nدارایی‌های تأییدشده: {usable}\n\nآرشیو شامل مقاله، کپشن، هشتگ، پادکست، پرامپت کاور و قالب‌های تصویری است.', CONTROL_MENU)
                else:
                    safe = sum(1 for x in records if x.get('safe_for_assistant'))
                    tg_send(chat_id, f'🧠 نمایه دانش چت‌بات\n\nکل مدخل‌ها: {len(records)}\nمجاز برای پاسخ‌گویی: {safe}\n\nچت‌بات فقط از محتوای تأییدشده یا منتشرشده استفاده می‌کند و منابع نامعتبر را قطعی بیان نمی‌کند.', CONTROL_MENU)
            elif data in ('channel-reread', 'archive-ideas'):
                # Whole-channel reread of admin-approved lessons only.
                # Reads the durable archive + knowledge indexes (written when
                # the admin approved/published a package) and turns them into
                # coverage/gap reports and fresh idea briefs. Private review
                # only: nothing is published anywhere.
                def _load_records(p):
                    try:
                        value = json.loads(gh_text(p, SITE_REPO) or '[]')
                    except Exception:
                        return []
                    return value if isinstance(value, list) else []
                archive_records = _load_records('content-control/archive/index.json')
                knowledge_records = _load_records('content-control/knowledge/index.json')
                if data == 'channel-reread':
                    report = summarize_archive(archive_records, knowledge_records)
                    put_json('content-control/channel-reread.json', report, 'Update channel archive reread report', DRAFT_REPO)
                    gap_lines = '\n'.join(f"• {g['label']}: {'خالی' if g['status'] == 'missing' else 'کم'} ({g['lessons']} درس)" for g in report['gaps']) or '• شکاف مهمی نیست'
                    tg_send(chat_id, f"📖 بازخوانی آرشیو کانال Base\n\nکل آموزش‌های تأییدشده خوانده‌شده: {report['total_lessons']}\nآرشیو: {report['archive_records']} | دانش چت‌بات: {report['knowledge_records']}\n\nشکاف‌های آموزشی:\n{gap_lines}\n\nکلیدواژه‌های پرتکرار: {', '.join(report['top_keywords'][:8]) or '—'}\n\n🔒 فقط آموزش‌های تأییدشده/منتشرشده خوانده شدند؛ این گزارش فقط برای بررسی شماست و چیزی منتشر نمی‌شود.", OPERATIONS_MENU)
                else:
                    result = build_archive_ideas(archive_records, knowledge_records)
                    put_json('content-control/archive-ideas.json', result, 'Update archive-derived content ideas', DRAFT_REPO)
                    lines = ['💡 ایده‌های تازه از آموزش‌های آرشیو کانال:']
                    for i, idea in enumerate(result['ideas'][:8], 1):
                        lines.append(f"{i}. [{idea['format']}] {idea['title']}\n   قلاب: {idea['hook']}")
                    if not result['ideas']:
                        lines.append('هنوز آموزش تأییدشده‌ای در آرشیو نیست؛ اول یک بسته را بررسی و تأیید کنید.')
                    lines.append(f"\nکل آموزش‌های خوانده‌شده: {result['summary']['total_lessons']}")
                    lines.append('\n🔒 ایده‌ها فقط از آرشیو تأییدشده خودتان ساخته شدند؛ تولید و انتشار نهایی با بررسی و تصمیم شماست.')
                    tg_send(chat_id, '\n'.join(lines), OPERATIONS_MENU)
            elif data == 'question-insights':
                try:
                    unanswered = json.loads(gh_text('content-control/unanswered-questions.json', SITE_REPO) or '[]')
                except Exception:
                    unanswered = []
                try:
                    previous = json.loads(gh_text('content-control/question-insights.json', SITE_REPO) or '{}')
                except Exception:
                    previous = {}
                insights = build_question_insights(unanswered)
                previous_status = {x.get('id'): x.get('status') for x in previous.get('faq_candidates', []) + previous.get('challenge_candidates', [])}
                for group in ('faq_candidates', 'challenge_candidates'):
                    for candidate in insights[group]:
                        if candidate.get('id') in previous_status:
                            candidate['status'] = previous_status[candidate['id']]
                put_json('content-control/question-insights.json', insights, 'Update unanswered question insights', DRAFT_REPO)
                top = insights['faq_candidates'][:5]
                if top:
                    lines = ['📈 تحلیل سؤال‌های کاربران:', f"کل سؤال‌های ثبت‌شده: {insights['total_questions']}", '']
                    lines.extend(f"{i + 1}. {x['question']} | اولویت: {x['priority']} | {x['status']}" for i, x in enumerate(top))
                    lines.append('\n✅ از همین فهرست، کاندیدای FAQ و چالش ساخته شد؛ فعال‌سازی هنوز نیازمند بررسی مدیر است.')
                else:
                    lines = ['📈 هنوز سؤال بی‌پاسخ ثبت نشده است.']
                tg_send(chat_id, '\n'.join(lines), CONTROL_MENU)
                for candidate in top:
                    tg_send(chat_id, '❓ کاندیدای FAQ: ' + candidate['question'], candidate_keyboard('faq', candidate['id'], is_content_admin(chat_id)))
                for candidate in insights['challenge_candidates'][:5]:
                    tg_send(chat_id, '🎯 کاندیدای چالش: ' + candidate['question'] + '\nوضعیت: ' + candidate['status'], candidate_keyboard('challenge', candidate['id'], is_content_admin(chat_id)))
            elif data.startswith('candidate-'):
                parts = data.split(':', 2)
                action, kind, candidate_id = parts[0], parts[1], parts[2] if len(parts) > 2 else ''
                try:
                    insights = json.loads(gh_text('content-control/question-insights.json', SITE_REPO) or '{}')
                except Exception:
                    insights = {}
                group = 'faq_candidates' if kind == 'faq' else 'challenge_candidates'
                candidate = next((x for x in insights.get(group, []) if str(x.get('id')) == candidate_id), None)
                if not candidate:
                    tg_send(chat_id, '⚠️ کاندیدا پیدا نشد؛ دوباره گزارش را بسازید.', CONTROL_MENU)
                elif action == 'candidate-view':
                    tg_send(chat_id, ('❓ ' if kind == 'faq' else '🎯 ') + candidate.get('question', '') + '\nوضعیت: ' + candidate.get('status', 'needs_review'), candidate_keyboard(kind, candidate_id, is_content_admin(chat_id)))
                elif not is_content_admin(chat_id):
                    tg_send(chat_id, '⛔ تغییر وضعیت فقط برای مدیر مجاز است.', CONTROL_MENU)
                elif action == 'candidate-activate' and candidate.get('status') != 'approved':
                    tg_send(chat_id, '⚠️ ابتدا باید کاندیدا تأیید شود؛ سپس فعال‌سازی انجام می‌شود.', CONTROL_MENU)
                else:
                    candidate['status'] = 'approved' if action == 'candidate-approve' else 'rejected'
                    if action == 'candidate-activate':
                        candidate['status'] = 'active'
                        if kind == 'challenge':
                            candidate.update({
                                'category': candidate.get('category', 'پرسش کاربران'),
                                'difficulty': 'متوسط',
                                'options': ['بررسی آموزشی موضوع بر اساس آرشیو تأییدشده', 'تضمین سود بدون برنامه', 'نادیده‌گرفتن مدیریت ریسک', 'تصمیم‌گیری بدون تحلیل'],
                                'correct': 0,
                                'explanation': 'پاسخ باید با محتوای آموزشی تأییدشده آرشیو و اصول مدیریت ریسک بررسی شود.',
                                'tip': 'این چالش آموزشی است و نتیجه معاملاتی را تضمین نمی‌کند.',
                            })
                    candidate['reviewed_by'] = str(chat_id)
                    candidate['reviewed_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
                    put_json('content-control/question-insights.json', insights, 'Review FAQ or challenge candidate')
                    if action == 'candidate-activate':
                        active_path = 'content-control/active-faq.json' if kind == 'faq' else 'content-control/active-challenges.json'
                        active = [x for x in (insights.get(group, [])) if x.get('status') == 'active']
                        put_json(active_path, active, 'Update active reviewed candidates')
                    tg_send(chat_id, '✅ وضعیت کاندیدا ثبت شد: ' + candidate['status'], CONTROL_MENU)
            elif data == 'research-help':
                tg_send(chat_id, '📚 راهنمای تحقیق:\n\n۱) ایده و تحقیق: موضوعات روز و لینک منابع عمومی.\n۲) تحلیل رقبا: مقایسه منابع عمومی رقبای تنظیم‌شده.\n۳) تقویم محتوا: برنامه هفتگی از ایده‌های ثبت‌شده.\n\nهمه خروجی‌ها قبل از انتشار باید بررسی و بازنویسی شوند.', CONTROL_MENU)
            else:
                tg_send(chat_id, '📚 برای پردازش محتوای جدید، آن را در کانال Base منتشر کنید.', MAIN_MENU)
            results.append('callback-' + data)
            continue
        post = u.get('channel_post')
        if post:
            with PRIVATE_QUEUE_WRITE_LOCK:
                created = private_intake_queue.enqueue(
                    u, 'channel_post', _private_queue_fetch, _private_queue_put)
            results.append('channel-post-queued' if created else 'channel-post-already-queued')
            queued_intake = True
    if updates:
        state_save(st)
    if queued_intake:
        start_private_queue_worker()
    print('content-agent', len(updates), results)


def main():
    """Validate private storage, resume queued work, then exit gracefully."""
    try:
        validate_private_staging()
    except Exception as exc:
        print('content-agent-startup-blocked:', safe_error(exc))
        raise SystemExit(1)
    PRIVATE_QUEUE_STOP.clear()
    start_private_queue_worker()
    deadline = time.monotonic() + int(os.environ.get('CONTENT_RUN_SECONDS', '19800'))
    while time.monotonic() < deadline:
        try:
            process_once()
        except Exception as exc:
            print('content-agent-cycle-failed:', safe_error(exc))
        time.sleep(1)
    grace = int(os.environ.get('CONTENT_SHUTDOWN_GRACE_SECONDS', '480'))
    with PRIVATE_QUEUE_WRITE_LOCK:
        PRIVATE_QUEUE_STOP.set()
    PRIVATE_QUEUE_WAKE.set()
    if not PRIVATE_QUEUE_WORKER_DONE.wait(timeout=max(0, grace)):
        try:
            with PRIVATE_QUEUE_WRITE_LOCK:
                interrupted = private_intake_queue.recover_interrupted(
                    _private_queue_fetch, _private_queue_put)
            for item in interrupted:
                tg_send(CONTENT_ADMIN_CHAT_ID,
                        '⚠️ پردازش هنگام shutdown از مهلت تخلیه عبور کرد و برای جلوگیری از replay قرنطینه شد. '
                        'پیش‌نویس خصوصی را بررسی کنید. شناسه: ' + str(item.get('update_id', 'نامشخص')))
        except Exception as exc:
            print('private-queue-shutdown-quarantine-failed:', safe_error(exc))
        print('private-queue-worker-still-active-at-shutdown: in-flight work was quarantined when possible')


if __name__ == '__main__': main()
from channel_archive import build_ideas as build_archive_ideas, summarize_archive, competitor_gap_ideas
