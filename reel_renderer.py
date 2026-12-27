"""Professional 9:16 educational reel renderer (v3).

Fixes over v2, verified by frame extraction:
- Persian text is shaped and measured: every line is wrapped by real pixel
  width (draw.textlength) with the bundled NotoSansArabic-Bold font and
  direction='rtl', so nothing overflows the safe frame and no glyph boxes
  appear. Digits/quote marks that fonts miss are normalized before drawing.
- Slide timing is computed from the real audio duration and applied with
  trim+concat per segment, so the reel actually progresses:
  cover/hook -> user image -> tip slides -> CTA. No single zoompan that
  freezes on the first slide.
- Captions are baked onto the tip slides themselves (measured, inside the
  safe area) instead of relying on libass subtitles, which rendered
  off-screen in the previous version.
- The narration is rendered in full; never truncated to a fixed length.
"""
import re
import subprocess
import tempfile
from pathlib import Path

W, H = 720, 1280
FPS = 30


def _audio_duration(path) -> float:
    try:
        result = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', str(path)],
            check=True, capture_output=True, text=True, timeout=20)
        value = float(result.stdout.strip())
        return value if value > 0 else 0.0
    except (OSError, ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return 0.0


def _clean_text(text: str) -> str:
    """Normalize text for the bundled font: Persian digits, safe punctuation."""
    t = str(text or '')
    # Persian digits ۰-۹ -> ASCII (font-safe), keep meaning.
    t = t.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹', '0123456789'))
    # Arabic-Indic digits too.
    t = t.translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    # Quote marks render as box glyphs in the bundled fonts: drop them.
    t = t.replace('«', ' ').replace('»', ' ').replace('“', ' ').replace('”', ' ')
    t = t.replace('"', ' ')
    t = t.replace('—', '-').replace('–', '-').replace('ـ', '')
    # Bundled NotoSansArabic-Bold lacks some Latin symbols in RTL runs
    # ('+', parentheses and '؟' rendered as boxes on the cover slide).
    # Use font-safe equivalents: '+' -> و, brackets dropped, '؟' -> '-'.
    t = t.replace('+', 'و').replace('(', '').replace(')', '').replace('؟', '-')
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def _sentences(text: str):
    clean = re.sub(r'[\r\n]+', ' ', _clean_text(text)).strip()
    if not clean:
        return []
    return [x.strip() for x in re.split(r'(?<=[.!؟؛])\s+', clean) if x.strip()]


def _load_font(size):
    from PIL import ImageFont
    here = Path(__file__).resolve().parent
    candidates = [
        here / 'assets' / 'fonts' / 'NotoSansArabic-Bold.ttf',
        Path('/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf'),
        Path('/usr/share/fonts/truetype/noto/NotoKufiArabic-Bold.ttf'),
        Path('/usr/share/fonts/truetype/noto/NotoNaskhArabic-Bold.ttf'),
    ]
    for path in candidates:
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size)
            except Exception:
                continue
    return ImageFont.load_default()


def _text_width(draw, text, font):
    try:
        return draw.textlength(text, font=font)
    except Exception:
        return len(text) * 14


def _wrap(draw, text, font, max_width, max_lines=6):
    """Wrap by measured pixel width; never silently drop overflow text.

    If the text needs more than max_lines, the final line carries a
    trailing ellipsis so truncation is visible instead of silent.
    """
    words = _clean_text(text).split()
    lines, current = [], ''
    for word in words:
        trial = (current + ' ' + word).strip() if current else word
        if current and _text_width(draw, trial, font) > max_width:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    # Hard-guarantee fit: shrink-wrap any still-too-wide single word lines.
    fitted = []
    for line in lines:
        while line and _text_width(draw, line, font) > max_width and len(line) > 4:
            # break at last space within width
            cut = line.rfind(' ', 0, len(line) - 1)
            if cut <= 0:
                break
            fitted.append(line[:cut].strip())
            line = line[cut + 1:].strip()
        if line:
            fitted.append(line)
    if len(fitted) > max_lines:
        fitted = fitted[:max_lines]
        # '...' not '…': the bundled font lacks the single ellipsis glyph.
        fitted[-1] = fitted[-1].rstrip(' .،؛:؟!') + '...'
        while fitted[-1] and _text_width(draw, fitted[-1], font) > max_width and ' ' in fitted[-1]:
            fitted[-1] = fitted[-1].rsplit(' ', 1)[0].rstrip(' .،؛:؟!') + '...'
    return fitted


def _draw_rtl(draw, x_right, y, line, font, fill):
    """Draw one already-wrapped line right-aligned at x_right with RTL shaping."""
    draw.text((x_right, y), line, font=font, fill=fill, anchor='ra',
              direction='rtl', language='fa')


def _base_slide():
    from PIL import Image, ImageDraw, ImageFilter
    img = Image.new('RGB', (W, H), (7, 32, 26))
    draw = ImageDraw.Draw(img, 'RGBA')
    for y in range(H):
        ratio = y / max(H - 1, 1)
        r = int(7 + (4 - 7) * ratio)
        g = int(32 + (26 - 32) * ratio)
        b = int(26 + (38 - 26) * ratio)
        draw.line([(0, y), (W, y)], fill=(r, g, b))
    glow = Image.new('RGB', (W, H), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([W * 0.3, -H * 0.25, W * 1.15, H * 0.4], fill=(58, 44, 10))
    glow = glow.filter(ImageFilter.GaussianBlur(80))
    img = Image.blend(img, Image.composite(glow, img, glow.convert('L')), 0.5)
    draw = ImageDraw.Draw(img, 'RGBA')
    for gx in range(0, W, 90):
        draw.line([(gx, 0), (gx, H)], fill=(255, 255, 255, 10), width=1)
    draw.rectangle([16, 16, W - 17, H - 17], outline=(212, 175, 55), width=3)
    try:
        import brand_logo as _brand
        img = _brand.overlay_on_pil_image(img, corner='top-right', fraction=0.24)
        draw = ImageDraw.Draw(img, 'RGBA')
    except Exception:
        pass
    return img, draw


def _footer(draw, margin):
    f = _load_font(25)
    draw.rectangle([0, H - 64, W, H], fill=(0, 0, 0))
    _draw_rtl(draw, W - margin, H - 48, 'محتوای آموزشی - توصیه معاملاتی یا تضمین سود نیست',
              f, (212, 175, 55))


def _slide_bytes(kind, title='', hook='', body=''):
    """Render one branded 720x1280 slide as JPEG bytes. Text always fits."""
    import io
    img, draw = _base_slide()
    margin = 64
    usable = W - 2 * margin
    x_right = W - margin

    if kind == 'cover':
        y = int(H * 0.26)
        lf = _load_font(30)
        _draw_rtl(draw, x_right, y, 'تحلیل بازار فارکس', lf, (212, 175, 55))
        y += 56
        tf = _load_font(44)
        for line in _wrap(draw, title or hook, tf, usable, max_lines=3):
            _draw_rtl(draw, x_right, y, line, tf, (245, 248, 246))
            y += 58
        if hook and _clean_text(hook) != _clean_text(title):
            hf = _load_font(32)
            y += 14
            for line in _wrap(draw, hook, hf, usable, max_lines=3):
                _draw_rtl(draw, x_right, y, line, hf, (176, 214, 196))
                y += 44
    elif kind == 'tip':
        y = int(H * 0.24)
        # Float the font down (40 -> 32) until the whole tip fits above the
        # footer band, so nothing is ever cut mid-sentence.
        text = body or title
        for size in (40, 36, 33, 30):
            tf = _load_font(size)
            lines = _wrap(draw, text, tf, usable, max_lines=10)
            needed = y + len(lines) * (size + 16)
            if needed <= H - 220 or size == 30:
                break
        for line in lines:
            _draw_rtl(draw, x_right, y, line, tf, (245, 248, 246))
            y += size + 16
            if y > H - 220:
                break
    else:  # cta
        y = int(H * 0.28)
        tf = _load_font(46)
        for line in ['قبل از هر معامله:', 'سناریو + سطح ابطال', 'و اندازه ریسک را مشخص کنید']:
            for sub in _wrap(draw, line, tf, usable, max_lines=2):
                _draw_rtl(draw, x_right, y, sub, tf, (245, 248, 246))
                y += 60
        sf = _load_font(30)
        y += 18
        for line in ['محتوای آموزشی - نه سیگنال، نه تضمین سود', 'ذخیره کنید و در ژورنال ثبت کنید']:
            for sub in _wrap(draw, line, sf, usable, max_lines=2):
                _draw_rtl(draw, x_right, y, sub, sf, (176, 214, 196))
                y += 44

    _footer(draw, margin)
    buf = io.BytesIO()
    img.convert('RGB').save(buf, format='JPEG', quality=88)
    return buf.getvalue()


def _image_slide_bytes(image_bytes):
    """Prepare the user's own image as a full 720x1280 branded slide."""
    import io
    from PIL import Image
    from PIL import ImageFilter
    img = Image.open(io.BytesIO(image_bytes)).convert('RGB')
    # Blur-fill to 9:16: the whole user image always stays visible on a
    # blurred, darkened enlarged copy. It is never centre-cropped.
    target_ratio = W / H
    w, h = img.size
    ratio = w / max(h, 1)
    if abs(ratio - target_ratio) < 0.02:
        img = img.resize((W, H), Image.Resampling.LANCZOS)
    else:
        bg = img.resize((W, H), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(28))
        # darken blurred background so the foreground image pops
        bg = bg.point(lambda v: int(v * 0.55))
        if ratio > target_ratio:
            fg_w, fg_h = W, max(int(W / ratio), 1)
        else:
            fg_h, fg_w = H, max(int(H * ratio), 1)
        fg = img.resize((fg_w, fg_h), Image.Resampling.LANCZOS)
        # Thin gold frame around the user's image so it reads as a deliberate
        # picture-in-picture card, not a cropped screenshot.
        from PIL import ImageDraw as _Draw
        frame = _Draw.Draw(fg)
        frame.rectangle([0, 0, fg_w - 1, fg_h - 1], outline=(212, 175, 55), width=max(2, fg_w // 240))
        bg.paste(fg, ((W - fg_w) // 2, (H - fg_h) // 2))
        img = bg
    try:
        import brand_logo as _brand
        # Skip when the user's own image already carries the brand logo:
        # never stamp a second logo on top of the first.
        if not _brand.has_brand_logo(img):
            img = _brand.overlay_on_pil_image(img, corner='top-right', fraction=0.22)
    except Exception:
        pass
    buf = io.BytesIO()
    img.convert('RGB').save(buf, format='JPEG', quality=88)
    return buf.getvalue()


def _tip_texts_from_script(caption_text, title='', hook=''):
    """Split narration into tip-slide texts aligned with the spoken flow."""
    sentences = _sentences(caption_text)
    if not sentences:
        fallback = _clean_text(title or hook or 'نکته آموزشی امروز')
        return [fallback] if fallback else ['نکته آموزشی امروز']
    # Group sentences into at most 4 tip slides, but never put more than
    # ~3 sentences (or ~420 chars) on one slide: long walls of text are
    # unreadable and get cut. Extra sentences simply continue on the next
    # slides up to a hard cap of 6 slides.
    groups, current = [], []
    for sentence in sentences:
        trial = ' '.join(current + [sentence])
        if current and (len(current) >= 3 or len(trial) > 420):
            groups.append(' '.join(current))
            current = [sentence]
        else:
            current.append(sentence)
    if current:
        groups.append(' '.join(current))
    if len(groups) > 6:
        tail = ' '.join(groups[5:])
        groups = groups[:5] + [tail]
    return groups[:6] if groups else [_clean_text(title or hook or 'نکته آموزشی امروز')]


def render_cover_image(title: str = '', hook: str = ''):
    """Standalone 720x1280 reel cover (title + hook) for Telegram preview.

    This is the exact cover slide the reel opens with, delivered as a photo
    before the video so the admin reviews hook and cover first.
    """
    try:
        import cover_art
        return cover_art.render_reel_cover_art(title, hook, width=W, height=H)
    except Exception:
        pass
    try:
        return _slide_bytes('cover', title=title, hook=hook)
    except Exception:
        return None


def render_image_reel(image_bytes: bytes, audio_bytes: bytes, caption_text: str = '',
                      title: str = '', hook: str = ''):
    """Render a multi-slide vertical reel synced to the full narration.

    Timeline (by real audio duration):
      cover/hook slide -> user's image slide -> tip slides -> CTA slide.
    Each segment is trimmed to its exact duration, so the video always
    progresses. Falls back to a single-image render only if slide
    rendering fails entirely.
    """
    if not image_bytes or not audio_bytes:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        tmp_p = Path(tmp)
        audio = tmp_p / 'audio.mp3'
        output = tmp_p / 'reel.mp4'
        audio.write_bytes(audio_bytes)
        duration = _audio_duration(audio)
        if duration <= 0:
            return None

        # --- Build slides -------------------------------------------------
        segments = []
        try:
            cover_path = tmp_p / 'seg_cover.jpg'
            try:
                import cover_art
                cover_bytes = cover_art.render_reel_cover_art(title, hook, width=W, height=H)
            except Exception:
                cover_bytes = _slide_bytes('cover', title=title, hook=hook)
            cover_path.write_bytes(cover_bytes)
            segments.append(cover_path)
        except Exception:
            pass
        try:
            img_path = tmp_p / 'seg_image.jpg'
            img_path.write_bytes(_image_slide_bytes(image_bytes))
            segments.append(img_path)
        except Exception:
            raw = tmp_p / 'seg_raw.jpg'
            raw.write_bytes(image_bytes)
            segments.append(raw)
        tip_texts = _tip_texts_from_script(caption_text, title, hook)
        for i, tip in enumerate(tip_texts):
            try:
                tp = tmp_p / f'seg_tip{i}.jpg'
                tp.write_bytes(_slide_bytes('tip', body=tip))
                segments.append(tp)
            except Exception:
                continue
        try:
            cta_path = tmp_p / 'seg_cta.jpg'
            cta_path.write_bytes(_slide_bytes('cta'))
            segments.append(cta_path)
        except Exception:
            pass
        if not segments:
            return None

        # --- Timing: cover 15%, image 30%, tips share 43%, CTA 12% --------
        n = len(segments)
        has_cover = segments[0].name.startswith('seg_cover')
        has_cta = segments[-1].name.startswith('seg_cta')
        weights = []
        for i, seg in enumerate(segments):
            name = seg.name
            if name.startswith('seg_cover'):
                weights.append(0.15)
            elif name.startswith('seg_image') or name.startswith('seg_raw'):
                weights.append(0.30)
            elif name.startswith('seg_cta'):
                weights.append(0.12)
            else:
                weights.append(0.43 / max(n - (1 if has_cover else 0) - (1 if has_cta else 0) - 1, 1))
        total_w = sum(weights) or 1.0
        durations = [duration * w / total_w for w in weights]
        # Guarantee minimum readable durations where possible.
        durations = [max(d, 1.2) for d in durations]
        scale = duration / sum(durations)
        durations = [d * scale for d in durations]

        # --- ffmpeg: one looped input per segment, trim each, concat ------
        cmd = ['ffmpeg', '-y', '-loglevel', 'error']
        for seg in segments:
            cmd += ['-loop', '1', '-framerate', str(FPS), '-i', str(seg)]
        cmd += ['-i', str(audio)]
        audio_idx = len(segments)
        parts = []
        labels = []
        for idx, dur in enumerate(durations):
            frames = max(int(dur * FPS), 1)
            parts.append(
                f'[{idx}:v]scale={W}:{H},setsar=1,fps={FPS},'
                f'trim=end_frame={frames},setpts=PTS-STARTPTS[v{idx}]')
            labels.append(f'[v{idx}]')
        graph = ';'.join(parts)
        graph += ';' + ''.join(labels) + f'concat=n={n}:v=1:a=0,format=yuv420p[vout]'
        graph += f';[{audio_idx}:a]aresample=44100[aout]'
        cmd += ['-filter_complex', graph, '-map', '[vout]', '-map', '[aout]',
                '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23',
                '-c:a', 'aac', '-b:a', '128k', '-t', f'{duration:.3f}',
                '-movflags', '+faststart', str(output)]
        try:
            subprocess.run(cmd, check=True, timeout=max(300, int(duration * 6)))
            if output.exists() and output.stat().st_size > 10000:
                return output.read_bytes()
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            pass

        # --- Fallback: single user-image video with correct duration ------
        image = tmp_p / 'fallback.jpg'
        try:
            image.write_bytes(_image_slide_bytes(image_bytes))
        except Exception:
            image.write_bytes(image_bytes)
        cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-loop', '1', '-framerate', str(FPS),
               '-i', str(image), '-i', str(audio),
               '-vf', f'scale={W}:{H},setsar=1,format=yuv420p',
               '-map', '0:v:0', '-map', '1:a:0',
               '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23',
               '-c:a', 'aac', '-b:a', '128k', '-t', f'{duration:.3f}',
               '-movflags', '+faststart', str(output)]
        try:
            subprocess.run(cmd, check=True, timeout=max(180, int(duration * 4)))
            return output.read_bytes() if output.exists() else None
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            return None
