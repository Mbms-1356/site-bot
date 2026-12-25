"""Private Telegram intake orchestration for the content factory."""
import hashlib
import io
from pathlib import Path

from content_package import make_package, score_package
try:
    from cover_generator import generate_cover
except Exception:  # cover generation must never break intake
    generate_cover = None
from content_control import save_package
from file_intake import classify, extract_text, ocr_image


PREVIEW_DIR = 'content-control/previews/'


class RetryableIntakeError(RuntimeError):
    """A transient intake failure that should use the durable queue backoff."""


def _compact_image(data):
    """Create a smaller readable archive copy; OCR still uses the original bytes."""
    try:
        from PIL import Image
        image = Image.open(io.BytesIO(data)).convert('RGB')
        image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, format='JPEG', quality=82, optimize=True, progressive=True)
        return out.getvalue()
    except Exception:
        return data


def _result_links(package, media_url=''):
    package_id = package.get('id', '')
    return (f'🆔 شناسه پیش‌نویس: {package_id}\n'
            '🔒 متن، تصویر و فایل‌های بازبینی در فضای خصوصی نگهداری می‌شوند؛ هنوز چیزی منتشر نشده است.')


def _intake_ref(request_id):
    return f'telegram-intake:{request_id}' if request_id is not None else ''


def _store_preview(put_binary, package_id, label, data, suffix):
    if not put_binary or not data:
        return ''
    path = f'{PREVIEW_DIR}generated/{package_id}-{label}{suffix}'
    put_binary(path, data, 'Store private ' + label + ' review preview')
    return path


def _generate_cover_asset(package, put_binary, title=''):
    """Generate a real cover, store it privately, and mark visuals.

    Returns JPEG bytes (also stored) or None. Failures are non-fatal: the
    package stays valid without a generated cover.
    """
    if generate_cover is None:
        return None
    try:
        data, provider = generate_cover(title or package.get('article', {}).get('title', ''), '')
    except Exception:
        return None
    if not data:
        return None
    visuals = package.setdefault('visuals', {})
    visuals['status'] = 'generated_private_review'
    visuals['generation'] = {'provider': provider, 'approved_by': None, 'approved_at': None}
    visuals['cover_verified'] = True
    if put_binary:
        path = _store_preview(put_binary, package['id'], 'cover', data, '.jpg')
        if path:
            visuals['cover_path'] = path
    return data


def process_private_upload(msg, state, file_bytes, transcribe, make_article, gh_text, put_json,
                           tg_send, menu, put_binary=None, analyze_image=None,
                           drive_upload=None, drive_json=None, make_audio=None,
                           render_reel=None, tg_upload=None, preview_package_fn=None,
                           request_id=None):
    """Turn an admin-submitted message/file into a private, review-only package.

    ``drive_upload`` and ``drive_json`` are retained in the signature for older
    callers but intentionally unused. All persistence is through the callbacks
    supplied by the caller, which must target the approved private repository.
    """
    chat_id = msg.get('chat', {}).get('id')
    if not chat_id:
        return False

    if msg.get('text') and not msg['text'].startswith('/'):
        text = msg['text'].strip()
        if not text:
            return False
        article = make_article(text, '')
        if not article:
            tg_send(chat_id, '⚠️ تولید پیش‌نویس انجام نشد؛ متن را کوتاه‌تر یا دوباره ارسال کنید.', menu)
            raise RetryableIntakeError('article generation returned no draft')
        package = make_package(article, _intake_ref(request_id), text, '')
        audio_preview = make_audio(article.get('podcast_script', '')) if make_audio else None
        if audio_preview:
            path = _store_preview(put_binary, package['id'], 'podcast', audio_preview, '.mp3')
            if path:
                package.setdefault('review', {})['preview_audio_path'] = path
        cover_preview = _generate_cover_asset(package, put_binary, article.get('title', ''))
        score_package(package)
        save_package(package, lambda path: gh_text(path),
                     lambda path, value, message: put_json(path, value, message))
        if cover_preview and tg_upload:
            tg_upload('sendPhoto', 'photo', package.get('slug', 'cover') + '.jpg', cover_preview,
                      chat_id, '🎨 کاور تولیدشده برای بررسی — هنوز منتشر نشده است', menu)
        if audio_preview and tg_upload:
            tg_upload('sendAudio', 'audio', package.get('slug', 'podcast') + '.mp3', audio_preview,
                      chat_id, '🔊 پیش‌نمایش صوتی متن — هنوز منتشر نشده است', menu)
        if preview_package_fn:
            preview_package_fn(chat_id, package, article)
        tg_send(chat_id, f"✅ متن دریافت شد و پیش‌نویس خصوصی ساخته شد.\n📊 امتیاز: {package['quality']['score']}\n\n{_result_links(package)}", menu)
        return True

    name, file_id, kind = '', None, ''
    if msg.get('document'):
        doc = msg['document']
        name = doc.get('file_name', 'upload.bin')
        file_id = doc.get('file_id')
    elif msg.get('photo'):
        file_id = msg['photo'][-1].get('file_id')
        name = 'upload.jpg'
        kind = 'photo'
    elif msg.get('audio'):
        audio = msg['audio']
        file_id = audio.get('file_id')
        name = audio.get('file_name', 'upload.mp3')
        kind = 'audio'
    elif msg.get('voice'):
        file_id = msg['voice'].get('file_id')
        name = 'upload.ogg'
        kind = 'voice'
    elif msg.get('video'):
        file_id = msg['video'].get('file_id')
        name = 'upload.mp4'
        kind = 'video'
    else:
        return False

    try:
        tg_send(chat_id, '⏳ فایل دریافت شد؛ در حال بررسی و ساخت بسته محتوا هستم...', menu)
        data = file_bytes(file_id)
    except Exception:
        tg_send(chat_id, '⚠️ دریافت فایل از تلگرام ناموفق بود. لطفاً همان فایل را دوباره ارسال کنید.', menu)
        raise RetryableIntakeError('Telegram file download failed') from None

    category = classify(name, kind)
    media_path = ''
    archive_data = _compact_image(data) if category == 'image' else data
    if category in ('image', 'audio', 'video', 'document'):
        if not put_binary:
            raise RuntimeError('private media storage is not configured')
        digest = hashlib.sha256(data).hexdigest()[:20]
        suffix = Path(name or 'upload.bin').suffix.lower()
        if suffix not in ('.jpg', '.jpeg', '.png', '.webp', '.mp3', '.m4a', '.wav', '.ogg',
                          '.mp4', '.mov', '.mkv', '.webm', '.pdf', '.docx', '.txt', '.md', '.rtf'):
            suffix = '.bin'
        media_path = f'{PREVIEW_DIR}media/{digest}{suffix}'
        put_binary(media_path, archive_data, 'Store private review preview ' + category)

    if category == 'image':
        extracted = ocr_image(data, name)
        visual_analysis = analyze_image(data, name) if analyze_image else ''
        if not extracted:
            extracted = visual_analysis
            if not extracted:
                tg_send(chat_id, '⚠️ عکس دریافت شد، اما متن یا تحلیل قابل‌اعتمادی پیدا نشد. لطفاً عکس واضح‌تر یا Caption آموزشی ارسال کنید.', menu)
                return True
        caption = (msg.get('caption') or '').strip()
        source = (caption + '\n\n' if caption else '') + extracted
        if visual_analysis and visual_analysis not in source:
            source += '\n\nتحلیل بصری آموزشی:\n' + visual_analysis
        article = make_article(source, '')
        if not article:
            tg_send(chat_id, '⚠️ متن عکس استخراج شد، اما تولید پیش‌نویس ناموفق بود.', menu)
            raise RetryableIntakeError('article generation returned no draft')

        package = make_package(article, _intake_ref(request_id), source, '')
        package.setdefault('source', {})['type'] = 'image-ocr'
        package['source']['ocr_text'] = extracted[:12000]
        package['source']['image_analysis'] = visual_analysis[:8000]
        if media_path:
            package['source']['media_path'] = media_path
            package['source']['preview_path'] = media_path
            package['source']['media_type'] = 'image'

        audio_preview = make_audio(article.get('podcast_script', '')) if make_audio else None
        if audio_preview:
            audio_path = _store_preview(put_binary, package['id'], 'podcast', audio_preview, '.mp3')
            if audio_path:
                package.setdefault('review', {})['preview_audio_path'] = audio_path

        reel_preview = None
        if render_reel:
            reel_script = article.get('reel_script') or article.get('podcast_script', '')
            reel_audio = make_audio(reel_script) if make_audio else None
            if reel_audio:
                try:
                    _hooks = (package.get('short_video') or {}).get('hooks') or []
                    reel_preview = render_reel(data, reel_audio, reel_script,
                                               title=article.get('title', ''),
                                               hook=(_hooks[0] if _hooks else ''))
                except TypeError:
                    try:
                        reel_preview = render_reel(data, reel_audio, reel_script)
                    except Exception:
                        reel_preview = None
                except Exception:
                    reel_preview = None
            if reel_preview:
                reel_path = _store_preview(put_binary, package['id'], 'reel', reel_preview, '.mp4')
                if reel_path:
                    package.setdefault('short_video', {})['preview_path'] = reel_path
                    package['short_video']['status'] = 'rendered'
                    package['short_video']['format'] = 'mp4'
                    package['short_video']['aspect_ratio'] = '9:16'

        cover_preview = _generate_cover_asset(package, put_binary, article.get('title', ''))
        score_package(package)
        save_package(package, lambda path: gh_text(path),
                     lambda path, value, message: put_json(path, value, message))
        if tg_upload:
            # Reel cover first: the admin reviews title + hook before the video.
            try:
                import reel_renderer as _reel_renderer
                _reel_cover = _reel_renderer.render_cover_image(
                    title=article.get('title', ''),
                    hook=((package.get('short_video') or {}).get('hooks') or [''])[0])
            except Exception:
                _reel_cover = None
            if _reel_cover:
                tg_upload('sendPhoto', 'photo', package.get('slug', 'reel-cover') + '.jpg',
                          _reel_cover, chat_id,
                          '🎬 کاور ریلز (عنوان و قلاب) — هنوز منتشر نشده است', menu)
            tg_upload('sendPhoto', 'photo', package.get('slug', 'cover') + '.jpg', data, chat_id,
                      '🖼 پیش‌نمایش عکس ورودی — هنوز منتشر نشده است', menu)
            if audio_preview:
                tg_upload('sendAudio', 'audio', package.get('slug', 'podcast') + '.mp3', audio_preview,
                          chat_id, '🔊 پیش‌نمایش صوتی مقاله — هنوز منتشر نشده است', menu)
            if reel_preview:
                tg_upload('sendVideo', 'video', package.get('slug', 'reel') + '.mp4', reel_preview,
                          chat_id, '🎬 پیش‌نمایش ویدیوی آموزشی کامل ۹:۱۶ — هنوز منتشر نشده است', menu)
        if preview_package_fn:
            preview_package_fn(chat_id, package, article, audio_preview, reel_preview, data, False)
        tg_send(chat_id, f"✅ عکس با OCR خوانده شد و پیش‌نویس خصوصی ساخته شد.\n🔎 متن استخراج‌شده: {len(extracted)} کاراکتر\n📊 امتیاز: {package['quality']['score']}\n\n{_result_links(package)}", menu)
        return True

    extracted = transcribe(data, name) if category in ('audio', 'video') else extract_text(data, name)
    if not extracted:
        tg_send(chat_id, '⚠️ فایل دریافت شد، اما متن قابل استخراج نبود. برای PDF اسکن‌شده و عکس، OCR در مرحله بعد فعال می‌شود.', menu)
        return True
    article = make_article(extracted, '')
    if not article:
        tg_send(chat_id, '⚠️ فایل خوانده شد اما تولید پیش‌نویس ناموفق بود.', menu)
        raise RetryableIntakeError('article generation returned no draft')

    package = make_package(article, _intake_ref(request_id), extracted, extracted)
    if media_path:
        package.setdefault('source', {})['media_path'] = media_path
        package['source']['preview_path'] = media_path
        package['source']['media_type'] = category
    audio_preview = make_audio(article.get('podcast_script', '')) if make_audio else None
    if audio_preview:
        audio_path = _store_preview(put_binary, package['id'], 'podcast', audio_preview, '.mp3')
        if audio_path:
            package.setdefault('review', {})['preview_audio_path'] = audio_path
    cover_preview = _generate_cover_asset(package, put_binary, article.get('title', ''))
    score_package(package)
    save_package(package, lambda path: gh_text(path),
                 lambda path, value, message: put_json(path, value, message))
    if audio_preview and tg_upload:
        tg_upload('sendAudio', 'audio', package.get('slug', 'podcast') + '.mp3', audio_preview,
                  chat_id, '🔊 پیش‌نمایش صوتی فایل — هنوز منتشر نشده است', menu)
    if preview_package_fn:
        preview_package_fn(chat_id, package, article, None, None, None, True,
                           data if media_path else None, name, category)
    tg_send(chat_id, f"✅ فایل دریافت و پیش‌نویس خصوصی ساخته شد.\n📄 نوع: {category}\n📊 امتیاز: {package['quality']['score']}\n\n{_result_links(package)}", menu)
    return True
