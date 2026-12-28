"""Private Telegram intake orchestration for the content factory."""
import hashlib
import io
import json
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


def _cover_caption(package, kind_label='کاور'):
    """Short photo caption: title + hook only (full text comes as its own
    copy-ready messages from preview_package). No explanatory dump."""
    article = package.get('article', {}) or {}
    title = str(article.get('title', '') or '').strip()
    hooks = (package.get('short_video') or {}).get('hooks') or []
    hook = str(hooks[0] or '').strip() if hooks else ''
    parts = [f'🎨 {kind_label} — برای بررسی']
    if title:
        parts.append(title)
    if hook and hook != title:
        parts.append(hook)
    return '\n'.join(parts)[:1000]


def _platform_caption(package, key):
    """Full copy-ready caption/text for one platform (no extra explanation)."""
    item = (package.get('platforms', {}) or {}).get(key, {}) or {}
    text = item.get('caption') or item.get('text') or item.get('description') or ''
    return str(text).strip()


def _intake_ref(request_id):
    return f'telegram-intake:{request_id}' if request_id is not None else ''


def _store_preview(put_binary, package_id, label, data, suffix):
    if not put_binary or not data:
        return ''
    path = f'{PREVIEW_DIR}generated/{package_id}-{label}{suffix}'
    put_binary(path, data, 'Store private ' + label + ' review preview')
    return path


def _generate_cover_asset(package, put_binary, title='', hook=''):
    """Generate a real cover, store it privately, and mark visuals.

    Returns JPEG bytes (also stored) or None. Failures are non-fatal: the
    package stays valid without a generated cover.
    """
    if generate_cover is None:
        return None
    try:
        article = package.get('article', {}) or {}
        if not hook:
            hooks = (package.get('short_video') or {}).get('hooks') or []
            hook = hooks[0] if hooks else ''
        try:
            data, provider = generate_cover(
                title or article.get('title', ''), article.get('description', ''), hook)
        except TypeError:
            data, provider = generate_cover(title or article.get('title', ''), '')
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


def _call_make_article(make_article, source, transcript='', brief=None):
    """Call make_article with the evidence brief when the callback accepts it.

    Older two-argument callbacks (and existing test doubles) keep working;
    the real content_agent.make_article accepts the brief as third argument.
    """
    if brief is None:
        return make_article(source, transcript)
    try:
        import inspect
        params = list(inspect.signature(make_article).parameters.values())
    except (TypeError, ValueError):
        try:
            return make_article(source, transcript, brief)
        except TypeError:
            return make_article(source, transcript)
    accepts = (len(params) >= 3
               or any(p.kind == p.VAR_POSITIONAL for p in params)
               or any(p.kind == p.VAR_KEYWORD for p in params))
    return make_article(source, transcript, brief) if accepts else make_article(source, transcript)


PLATFORM_LABELS = {
    'website_cover': 'کاور سایت 1200×630',
    'instagram_portrait': 'اینستاگرام عمودی 1080×1350',
    'instagram_square': 'اینستاگرام مربع 1080×1080',
    'reels_story': 'ریلز/استوری 1080×1920',
    'youtube_thumbnail': 'بندانگشتی یوتیوب 1280×720',
}


def _platform_assets_for(package, put_binary, image_bytes, source_has_logo=None):
    """Render and privately store one variant per platform size.

    Returns {name: jpeg_bytes} for delivery to the admin chat. Failures are
    non-fatal: the package stays valid without platform variants.
    """
    if not image_bytes:
        return {}
    try:
        from platform_assets import render_platform_set
        rendered = render_platform_set(image_bytes, source_has_logo=source_has_logo)
    except Exception:
        return {}
    if not rendered:
        return {}
    files = {}
    for name, data in rendered.items():
        path = _store_preview(put_binary, package.get('id', ''), 'platform-' + name, data, '.jpg')
        if path:
            files[name] = path
    if files:
        visuals = package.setdefault('visuals', {})
        visuals['platform_files'] = files
        visuals.setdefault('status', 'platform_variants_ready')
    return rendered


def _send_platform_assets(tg_upload, package, rendered, chat_id, menu=None):
    """Deliver every platform variant to the admin's private chat only."""
    if not tg_upload or not rendered:
        return
    slug = package.get('slug', 'content')
    for name, data in rendered.items():
        label = PLATFORM_LABELS.get(name, name)
        tg_upload('sendPhoto', 'photo', f'{slug}-{name}.jpg', data, chat_id,
                  f'🖼 {label}', menu)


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
                      chat_id, _cover_caption(package, 'کاور'), menu)
        if audio_preview and tg_upload:
            tg_upload('sendAudio', 'audio', package.get('slug', 'podcast') + '.mp3', audio_preview,
                      chat_id, '🔊 صوت', menu)
        if preview_package_fn:
            preview_package_fn(chat_id, package, article)
        if not preview_package_fn:
            # No preview callback: still deliver the full copy-ready texts.
            for _key in ('instagram', 'telegram', 'youtube'):
                _txt = _platform_caption(package, _key)
                if _txt:
                    tg_send(chat_id, _txt, menu)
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
        # Trade-report mode is a single-message delivery (admin rule): no
        # progress chatter, no separate confirmation — exactly ONE photo
        # message (logo-branded chart + signal caption) per report.
        _is_trade_photo = (
            kind == 'photo'
            and ((isinstance(state, dict) and state.get('mode') == 'trade-report')
                 or bool((msg.get('caption') or '').strip()
                         and any(w in (msg.get('caption') or '')
                                 for w in ('ورود', 'حد ضرر', 'هدف', 'گزارش معامله')))))
        # Admin rule: no progress chatter for ANY intake — deliver only the
        # finished assets/texts once. (Trade photos were already silent;
        # now text/image/file intakes are silent too until delivery.)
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
        # TradingView trade-report mode must be detected BEFORE vision:
        # vision_analyze only picks the structured trade-report prompt when
        # the filename ends with 'trade-report.jpg', but Telegram photo
        # uploads arrive as 'upload.jpg'. So detect the button state /
        # correction caption first, keep the real name for OCR, and pass
        # the special name only to vision. The admin's typed levels always
        # win; ambiguous readings ask instead of inventing numbers.
        # Private review only.
        _caption_now = (msg.get('caption') or '').strip()
        _trade_mode = (isinstance(state, dict) and state.get('mode') == 'trade-report') or bool(
            _caption_now and any(w in _caption_now for w in ('ورود', 'حد ضرر', 'هدف', 'گزارش معامله')))
        extracted = ocr_image(data, name)
        _vision_name = 'trade-report.jpg' if _trade_mode else name
        visual_analysis = analyze_image(data, _vision_name) if analyze_image else ''
        if _trade_mode:
            from trade_report import build_report as _build_trade_report
            from trade_report import detect_post_type as _detect_post_type
            _payload = {}
            if visual_analysis:
                try:
                    _start = visual_analysis.find('{')
                    _end = visual_analysis.rfind('}')
                    if _start >= 0 and _end > _start:
                        _payload = json.loads(visual_analysis[_start:_end + 1])
                except Exception:
                    _payload = {}
            # The same button serves live signals, still-open updates and
            # final results (TP/SL hit): the admin's caption words decide.
            _post_type = _detect_post_type(_caption_now, _payload)
            # Live price comes ONLY from the chart image itself (the axis
            # label matching the last candle's colour). No external/exchange
            # price is ever fetched for trade reports — everything needed
            # is already in the screenshot. Admin-typed live corrections in
            # the caption still win inside build_report.
            _result = _build_trade_report(_payload, _caption_now, post_type=_post_type)
            if isinstance(state, dict):
                state.pop('mode', None)
            if _result.get('status') == 'caption':
                _log = _result.get('log_record') or {}
                # Admin rule (2026-12-27): trade report = ONLY the branded
                # chart photo + its signal caption, as ONE message. No reel,
                # no audio, no cover, no platform captions, no confirmation
                # message, no Instagram/YouTube links in the caption.
                # The caption itself is built by trade_report (no links).
                _record = {
                    'slug': 'trade-report-' + str(_log.get('symbol') or 'xauusd').lower(),
                    'symbol': _log.get('symbol') or '',
                    'direction': _log.get('direction') or '',
                    'caption': _result['caption'],
                    'char_count': _result.get('char_count'),
                    'corrections_applied': _result.get('corrections_applied', []),
                    'computed': {k: _result['trade'].get(k) for k in
                                 ('entry', 'sl', 'tp', 'live', 'risk_points',
                                  'reward_points', 'rr', 'open_pl_points', 'open_pl_r')},
                    'post_type': _post_type,
                    'created_at': _result.get('generated_at', ''),
                }
                # Master prompt §9: deliver ONE edited chart — the circular
                # logo badged onto the chart itself (top-left, clear of the
                # right price axis). No-op if the chart already carries it.
                _chart_out = data
                try:
                    from brand_logo import branded_chart_bytes as _branded_chart
                    _chart_out = _branded_chart(data) or data
                except Exception:
                    _chart_out = data
                # Private archive copy only (no package, no preview fan-out):
                # the branded chart + a minimal trade log are stored in the
                # private repo for later review; nothing is published.
                try:
                    if put_binary:
                        _store_preview(put_binary, _record['slug'], 'trade-chart-branded',
                                       _chart_out, '.jpg')
                    put_json('content-control/trade-reports.json', _record,
                             'Store private trade report log')
                except Exception:
                    pass
                # THE single delivery message: photo + caption together.
                # Telegram caps photo captions at 1024 chars; trade_report
                # keeps captions at/below CAPTION_MAX_CHARS (900).
                _photo_caption = _result['caption']
                if tg_upload:
                    tg_upload('sendPhoto', 'photo', _record.get('slug', 'trade-report') + '.jpg',
                              _chart_out, chat_id, _photo_caption, menu)
                else:
                    tg_send(chat_id, _photo_caption, menu)
                return True
            tg_send(chat_id, _result.get('admin_message') or '📊 سطح‌ها خوانا نیست؛ مقادیر دقیق را در کپشن عکس بنویسید.', menu)
            return True
        if not extracted:
            extracted = visual_analysis
            if not extracted:
                tg_send(chat_id, '⚠️ عکس دریافت شد، اما متن یا تحلیل قابل‌اعتمادی پیدا نشد. لطفاً عکس واضح‌تر یا Caption آموزشی ارسال کنید.', menu)
                return True
        caption = (msg.get('caption') or '').strip()
        # Evidence first: read the whole upload, then generate only from it.
        from source_analysis import attach_evidence, build_evidence
        brief = build_evidence(
            kind='image', caption=caption, ocr_text=extracted,
            visual_analysis=visual_analysis, image_bytes=data)
        source = brief['prompt_block'] + '\n\n' + (caption + '\n\n' if caption else '') + extracted
        if visual_analysis and visual_analysis not in source:
            source += '\n\nتحلیل بصری آموزشی:\n' + visual_analysis
        article = _call_make_article(make_article, source, '', brief)
        if not article:
            tg_send(chat_id, '⚠️ متن عکس استخراج شد، اما تولید پیش‌نویس ناموفق بود.', menu)
            raise RetryableIntakeError('article generation returned no draft')

        package = make_package(article, _intake_ref(request_id), source, '')
        attach_evidence(package, brief)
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

        # Never mint a fresh cover when the upload itself already carries
        # the brand logo: the user's own branded image is the cover.
        cover_preview = None
        if not brief.get('has_brand_logo'):
            cover_preview = _generate_cover_asset(package, put_binary, article.get('title', ''))
        else:
            package.setdefault('visuals', {})['status'] = 'user_image_with_brand_logo'
        platform_rendered = _platform_assets_for(
            package, put_binary, data, source_has_logo=brief.get('has_brand_logo'))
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
            # Illustrated topic cover (real scene, not a plain page): deliver
            # it when the upload itself has no brand logo. The local engine
            # is free; an external provider is used only if configured.
            _illus_cover = None
            if not brief.get('has_brand_logo'):
                _illus_cover = cover_preview
            if _illus_cover:
                tg_upload('sendPhoto', 'photo', package.get('slug', 'cover') + '.jpg',
                          _illus_cover, chat_id, _cover_caption(package, 'کاور'), menu)
            if _reel_cover:
                tg_upload('sendPhoto', 'photo', package.get('slug', 'reel-cover') + '.jpg',
                          _reel_cover, chat_id,
                          _cover_caption(package, 'کاور ریلز'), menu)
            tg_upload('sendPhoto', 'photo', package.get('slug', 'input') + '.jpg', data, chat_id,
                      '🖼 عکس ورودی', menu)
            if audio_preview:
                tg_upload('sendAudio', 'audio', package.get('slug', 'podcast') + '.mp3', audio_preview,
                          chat_id, '🔊 صوت', menu)
            if reel_preview:
                tg_upload('sendVideo', 'video', package.get('slug', 'reel') + '.mp4', reel_preview,
                          chat_id, '🎬 ریلز', menu)
            _send_platform_assets(tg_upload, package, platform_rendered, chat_id, menu)
        if preview_package_fn:
            preview_package_fn(chat_id, package, article, audio_preview, reel_preview, data, False)
        if not preview_package_fn:
            for _key in ('instagram', 'telegram', 'youtube'):
                _txt = _platform_caption(package, _key)
                if _txt:
                    tg_send(chat_id, _txt, menu)
        return True

    from source_analysis import attach_evidence, build_evidence
    from file_intake import video_frames
    frames = video_frames(data, name) if category == 'video' else []
    frame_analyses = []
    if frames and analyze_image:
        for frame in frames:
            analysis = analyze_image(frame, 'frame.jpg')
            if analysis:
                frame_analyses.append(analysis)
    extracted = transcribe(data, name) if category in ('audio', 'video') else extract_text(data, name)
    if category == 'video' and not extracted and frame_analyses:
        extracted = '\n'.join(frame_analyses)
    if not extracted:
        tg_send(chat_id, '⚠️ فایل دریافت شد، اما متن قابل استخراج نبود. برای PDF اسکن‌شده عکس صفحات واضح‌تر یا برای ویدیو فایل صوتی واضح‌تر ارسال کنید.', menu)
        return True
    brief = build_evidence(
        kind=category, transcript=extracted if category in ('audio', 'video') else '',
        extracted_text=extracted if category not in ('audio', 'video') else '',
        frame_analyses=frame_analyses, frame_bytes=frames)
    evidence_source = extracted
    if brief.get('prompt_block'):
        evidence_source = brief['prompt_block'] + '\n\n' + extracted
    article = _call_make_article(make_article, evidence_source, '', brief)
    if not article:
        tg_send(chat_id, '⚠️ فایل خوانده شد اما تولید پیش‌نویس ناموفق بود.', menu)
        raise RetryableIntakeError('article generation returned no draft')

    package = make_package(article, _intake_ref(request_id), extracted, extracted)
    attach_evidence(package, brief)
    if media_path:
        package.setdefault('source', {})['media_path'] = media_path
        package['source']['preview_path'] = media_path
        package['source']['media_type'] = category
    audio_preview = make_audio(article.get('podcast_script', '')) if make_audio else None
    if audio_preview:
        audio_path = _store_preview(put_binary, package['id'], 'podcast', audio_preview, '.mp3')
        if audio_path:
            package.setdefault('review', {})['preview_audio_path'] = audio_path
    if not brief.get('has_brand_logo'):
        cover_preview = _generate_cover_asset(package, put_binary, article.get('title', ''))
    else:
        package.setdefault('visuals', {})['status'] = 'user_media_with_brand_logo'
        cover_preview = None
    platform_source = cover_preview or (frames[0] if frames else None)
    platform_rendered = _platform_assets_for(
        package, put_binary, platform_source,
        source_has_logo=brief.get('has_brand_logo') if platform_source is not cover_preview else False)
    score_package(package)
    save_package(package, lambda path: gh_text(path),
                 lambda path, value, message: put_json(path, value, message))
    if audio_preview and tg_upload:
        tg_upload('sendAudio', 'audio', package.get('slug', 'podcast') + '.mp3', audio_preview,
                  chat_id, '🔊 صوت', menu)
    if frames and tg_upload:
        tg_upload('sendPhoto', 'photo', package.get('slug', 'video-frame') + '.jpg', frames[0],
                  chat_id, '🎬 فریم ویدیو', menu)
    if cover_preview and tg_upload:
        tg_upload('sendPhoto', 'photo', package.get('slug', 'cover') + '.jpg', cover_preview,
                  chat_id, _cover_caption(package, 'کاور'), menu)
    _send_platform_assets(tg_upload, package, platform_rendered, chat_id, menu)
    if preview_package_fn:
        preview_package_fn(chat_id, package, article, None, None, None, True,
                           data if media_path else None, name, category)
    if not preview_package_fn:
        for _key in ('instagram', 'telegram', 'youtube'):
            _txt = _platform_caption(package, _key)
            if _txt:
                tg_send(chat_id, _txt, menu)
    return True
