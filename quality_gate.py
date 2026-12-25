"""Deterministic safety and quality checks for educational finance content."""
import hashlib
import io
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse

GUARANTEE_PATTERNS = [
    r'سود\s+(?:قطعی|تضمینی|حتمی)', r'درآمد\s+(?:قطعی|تضمینی)', r'بدون\s+ریسک',
    r'برد\s*۱۰۰\s*٪', r'برد\s*100\s*%', r'guaranteed\s+profit',
    r'risk[- ]?free', r'no\s+loss', r'100\s*%\s*win',
]
RISK_NOTICE_MARKERS = ('صرفاً آموزشی', 'صرفا آموزشی', 'توصیه معاملاتی', 'تضمین سود نیست', 'نتیجه معاملاتی تضمین')
REQUIRED_PLATFORMS = ('instagram', 'telegram', 'whatsapp', 'tiktok', 'youtube', 'linkedin')


def _text(value):
    if isinstance(value, dict):
        return ' '.join(_text(x) for x in value.values())
    if isinstance(value, (list, tuple)):
        return ' '.join(_text(x) for x in value)
    return str(value or '')


def _caption(item):
    if not isinstance(item, dict):
        return ''
    return _text(item.get('caption') or item.get('text') or item.get('description'))


def _is_http_url(value):
    try:
        parsed = urlparse(str(value or '').strip())
        return parsed.scheme in ('http', 'https') and bool(parsed.netloc)
    except Exception:
        return False


def verify_image_bytes(data):
    """Verify that staged cover bytes decode as an actual image."""
    if not data:
        return False
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
        return True
    except Exception:
        return False


def verify_video_bytes(data):
    """Run ffprobe on staged video bytes without assuming a local source path."""
    if not data:
        return {'checked': False, 'valid': False, 'reason': 'ویدیوی خالی است.'}
    try:
        with tempfile.TemporaryDirectory(prefix='forexin-video-check-') as directory:
            path = Path(directory) / 'staged-video.mp4'
            path.write_bytes(data)
            return _technical_video(path)
    except OSError as exc:
        return {'checked': False, 'valid': False, 'reason': f'video staging: {type(exc).__name__}'}


def _technical_video(path):
    """Return ffprobe diagnostics only when a real video path is available."""
    if not path:
        return {'checked': False, 'valid': None, 'reason': 'ویدیوی نهایی هنوز ساخته نشده است.'}
    p = Path(str(path))
    if not p.exists():
        return {'checked': True, 'valid': False, 'reason': 'مسیر ویدیوی اعلام‌شده وجود ندارد.'}
    try:
        out = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries',
             'format=duration:stream=codec_type,width,height,r_frame_rate',
             '-of', 'default=noprint_wrappers=1', str(p)],
            capture_output=True, text=True, timeout=20, check=True)
        text = out.stdout
        valid = 'codec_type=video' in text and 'width=' in text and 'height=' in text
        return {'checked': True, 'valid': valid, 'details': text[:1000]}
    except (OSError, subprocess.SubprocessError) as exc:
        return {'checked': True, 'valid': False, 'reason': f'ffprobe: {exc}'}


def audit_package(package):
    article = package.get('article', {}) or {}
    short = package.get('short_video', {}) or {}
    visuals = package.get('visuals', {}) or {}
    platforms = package.get('platforms', {}) or {}
    podcast = package.get('podcast', {}) or {}
    source = package.get('source', {}) or {}
    texts = [article.get('title', ''), article.get('description', ''), article.get('excerpt', '')]
    texts.extend(_text(x) for x in article.get('body', []))
    texts.extend(_text(value) for value in platforms.values())
    texts.extend((podcast.get('script', ''), short.get('script', ''),
                  short.get('caption_overlay', ''), short.get('subtitle', ''),
                  short.get('captions', ''), _text(short.get('hooks', []))))
    combined = '\n'.join(texts)
    violations = [pattern for pattern in GUARANTEE_PATTERNS
                  if re.search(pattern, combined, flags=re.IGNORECASE)]
    warnings = []
    has_notice = any(marker in combined for marker in RISK_NOTICE_MARKERS)
    if not has_notice:
        warnings.append('هشدار ریسک مالی در خروجی‌های انتشار پیدا نشد.')
    keywords = article.get('keywords', []) or []
    body = article.get('body', []) or []
    if len(keywords) < 3:
        warnings.append('حداقل سه کلمه کلیدی لازم است.')
    if len(body) < 3:
        warnings.append('بدنه مقاله برای انتشار کامل کوتاه است.')

    hooks = short.get('hooks', []) or []
    hook_text = ' '.join(map(str, hooks))
    hook_score = min(100, 40 if len(hooks) >= 2 else 0) + (30 if '?' in hook_text or '؟' in hook_text else 0) + (30 if len(hook_text) >= 60 else 0)
    if hook_score < 70:
        warnings.append('قلاب‌ها باید حداقل دو مورد، سؤال‌محور و قابل‌توجه باشند.')

    cta_text = ' '.join([_text(short.get('cta')), combined])
    has_cta = any(x in cta_text.lower() for x in ('ذخیره', 'بفرست', 'ببین', 'پشتیبانی', 'cta', 'follow', 'comment', 'ذخیره کنید', 'کانال'))
    if not has_cta:
        warnings.append('CTA مشخص برای تعامل یا ادامه مطالعه پیدا نشد.')

    caption_lengths = {key: len(_caption(platforms.get(key))) for key in REQUIRED_PLATFORMS}
    missing_platforms = [key for key in REQUIRED_PLATFORMS if not _caption(platforms.get(key))]
    if missing_platforms:
        warnings.append('خروجی این پلتفرم‌ها خالی است: ' + ', '.join(missing_platforms))
    if any(value < 40 for value in caption_lengths.values() if value):
        warnings.append('حداقل یکی از کپشن‌ها برای انتشار کوتاه است.')

    cover_text = _text(visuals.get('thumbnail_text'))
    source_type = source.get('media_type') or source.get('type')
    image_source = str(source_type or '').lower() in (
        'image', 'photo', 'image-ocr', 'channel-image-ocr')
    declared_cover = bool(visuals.get('cover_path') or visuals.get('cover_url'))
    if image_source:
        actual_cover = source.get('review_asset_verified') is True
    elif declared_cover:
        # Manual delivery: a verified private cover_path is sufficient; a
        # public cover_url is only required for the legacy publish path.
        actual_cover = visuals.get('cover_verified') is True and (
            _is_http_url(visuals.get('cover_url')) or bool(visuals.get('cover_path')))
    else:
        # A text/audio/document package does not require a cover that it will not publish.
        actual_cover = True
    has_cover = bool(cover_text and actual_cover)
    if not has_cover:
        warnings.append('تصویر واقعی کاور برای بازبینی انسانی آماده نشده است.')

    subtitle = short.get('subtitle') or short.get('captions') or short.get('srt_path')
    safe_frame = short.get('safe_frame') or short.get('subtitle_safe_area')
    if subtitle and not safe_frame:
        warnings.append('برای زیرنویس، قاب امن پلتفرمی ثبت نشده است.')

    fingerprint = hashlib.sha256((_text(source.get('url')) + '\n' + _text(article.get('title')) + '\n' + _text(article.get('excerpt'))).encode()).hexdigest()[:20]
    previous = package.get('duplicate_fingerprint') or package.get('source_fingerprint')
    duplicate = bool(previous and previous == fingerprint)
    if duplicate:
        warnings.append('اثر انگشت منبع با بسته قبلی یکسان است؛ از انتشار تکراری جلوگیری شود.')

    video_path = short.get('path') or short.get('video_path') or short.get('preview_path')
    video = _technical_video(video_path)
    if video_path and not Path(str(video_path)).exists():
        verified = short.get('technical_check') or {}
        if verified.get('checked') is True and verified.get('valid') is True:
            video = {'checked': True, 'valid': True, 'reason': 'staged video validated before approval'}
        elif str(video_path).startswith('content-control/previews/'):
            video = {'checked': False, 'valid': False,
                     'reason': 'private staged video has not passed ffprobe validation'}
    if video['valid'] is False:
        warnings.append(video.get('reason', 'کنترل فنی ویدئو ناموفق بود.'))

    checks = {
        'risk_notice': has_notice,
        'keywords': len(keywords) >= 3,
        'body': len(body) >= 3,
        'hook_strength': hook_score >= 70,
        'cta': has_cta,
        'platform_captions': not missing_platforms and all(v >= 40 for v in caption_lengths.values()),
        'cover': has_cover,
        'subtitle_safe_frame': not subtitle or bool(safe_frame),
        'not_duplicate': not duplicate,
        'video_technical': video['valid'] is not False,
    }
    quality_score = round(100 * sum(checks.values()) / len(checks))
    blocked = bool(violations) or not has_notice
    return {
        'passed': not blocked,
        'blocked': blocked,
        'violations': violations,
        'warnings': warnings,
        'score': quality_score,
        'checks': checks,
        'metrics': {'hook_score': hook_score, 'caption_lengths': caption_lengths,
                    'has_cover': has_cover, 'video': video, 'source_fingerprint': fingerprint},
    }
