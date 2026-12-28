"""Real cover generation for the Forexin content bot (manual delivery only).

The generated image is a review asset only: it is stored in the private
staging repository and delivered to the admin's private chat. It is never
published anywhere by the bot.

Free AI providers (admin request 2026-12-28: run the whole project free):
1. Pollinations with an account key (``POLLINATIONS_API_KEY``): real AI
   image models (nano-banana / flux) billed in Pollen. The models below are
   priced at effectively-zero Pollen per image (see the live catalog), but
   Pollinations does NOT grant a guaranteed free balance: the admin must
   confirm a free/Quest balance or a capped key budget before setting the
   secret. No card is required to create an account/key. Works in free mode.
2. Pollinations Classic keyless endpoint (``image.pollinations.ai``): no key
   and no account at all, rate-limited (about 1 image / 45s per IP), used as
   an automatic fallback so a cover is still an AI picture, not a blank page.
   It is on by default in free-only mode (``POLLINATIONS_CLASSIC=0`` turns it
   off; any rate-limit/offline failure falls back to the local renderer).
3. OpenAI-compatible external service, only when its API key is configured
   (``OPENAI_IMAGE_API_KEY`` or ``IMAGE_API_KEY``) AND free-only mode is off.
4. Local Pillow render (always available, no secret required): branded
   1200x630 cover with an abstract candlestick chart, Persian title text,
   and the standard educational risk notice.

Both paths return real JPEG bytes that pass ``verify_image_bytes``.
"""
import io
import json
import os
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

PROVIDER_LOCAL = 'local-pillow'
PROVIDER_EXTERNAL = 'external-api'
PROVIDER_POLLINATIONS = 'pollinations-free'
PROVIDER_POLLINATIONS_CLASSIC = 'pollinations-classic'

# Cheapest Pollinations image models (verified against the live catalog
# 2026-12-28). Prices are in Pollen per image: flux-3-image-klein is
# effectively zero, nano-banana models cost 0.00003 Pollen, z-image-turbo
# 0.004 Pollen. Order matters: best quality-per-Pollen first. These still
# spend account Pollen, so a key must be budget-capped (see module docstring).
POLLINATIONS_FREE_MODELS = [
    'google/gemini-nano-banana-3',
    'black-forest-labs/flux-3-image-klein',
    'google/gemini-nano-banana-2.1',
    'tongyi-mai/z-image-turbo',
]
POLLINATIONS_BASE = 'https://gen.pollinations.ai'
POLLINATIONS_CLASSIC_BASE = 'https://image.pollinations.ai'

# Pollinations Classic allows roughly one image per 45 seconds per IP.
# The bot runs on shared egress IPs (GitHub Actions), so requests are
# paced in-process: at least CLASSIC_MIN_INTERVAL seconds between calls,
# plus one short retry after a 402/429. Any failure still falls back to
# the local Pillow renderer, so pacing never blocks delivery.
CLASSIC_MIN_INTERVAL = 46.0
_classic_last_call_at = [0.0]


def _classic_pace():
    """Wait just long enough to respect the 1-image/45s-per-IP limit."""
    wait = CLASSIC_MIN_INTERVAL - (time.time() - _classic_last_call_at[0])
    if _classic_last_call_at[0] and wait > 0:
        time.sleep(min(wait, CLASSIC_MIN_INTERVAL))
    _classic_last_call_at[0] = time.time()

# English prompt used only for the optional external provider. The local
# renderer draws the Persian title itself, so no fake text is requested.
# The scene/palette follow the detected topic (cover_art.TOPICS) and the
# hook, so an external cover illustrates the same subject as the local one.
# Promptcraft (CapCut/Gemini-grade brief): concrete subject + composition +
# style + lighting + quality + explicit negatives. Generic one-liners
# ("modern financial background") produced weak covers; this forces a
# specific illustrated scene with a clean headline safe-area.
EXTERNAL_PROMPT_TEMPLATE = (
    'Premium forex education poster illustration about "{title}", topic: {topic}. '
    'Main illustrated scene: {scene}. Background: a related picture with faint topic '
    'texture across the frame and one large soft motif echo behind the subject only '
    '(not an empty gradient), calm dark negative space behind the headline panel. '
    'Style: modern premium fintech 3D-flat illustration, '
    'soft cinematic lighting, gentle depth of field, high contrast, sharp clean details, '
    'subtle golden rim light. Palette: {palette}. Composition: subject placed on the left '
    'and upper area inside safe margins, dark translucent headline panel area on the right side '
    'reserved for a Persian headline (no text drawn there), balanced hierarchy, poster-grade '
    'clarity at thumbnail size. Mood: {mood}. '
    'Strict negatives: no text, no letters, no numbers, no fake logo, no watermark, '
    'no buy/sell signal, no profit promise, no cash/coins/luxury props, no readable fake '
    'chart data, no stock-photo look, no blur, no clutter.'
)

TOPIC_PROMPTS = {
    'risk': ('risk management and stop-loss discipline',
             'a huge glowing golden shield rising from a dark reflective floor, a thin red stop-loss line beneath it, one bright green upward arrow beside the shield',
             'black, gold and one red accent'),
    'journal': ('trading journal and review habit',
                'a large glowing golden upward chart rising behind an open premium notebook on a dark reflective desk, checklist marks without readable words',
                'black, warm gold and cream'),
    'session': ('market sessions timing (London, New York, Frankfurt, Tokyo)',
                'a huge glowing golden clock face over a dark city-market horizon, golden session arcs sweeping across a rising gold chart',
                'black, deep navy and gold'),
    'news': ('economic calendar and news awareness',
             'a huge glowing golden announcement bell above a dark reflective floor, a rising gold chart and two bright highlighted calendar squares without text',
             'black, plum red and gold'),
    'scenario': ('trading scenario planning (main and alternative plan)',
                 'two glowing chart paths splitting from one point over a dark reflective floor, one bright gold path rising steeply and one red path falling away',
                 'black, gold and red'),
    'psychology': ('trading psychology and emotional discipline',
                  'a huge glowing golden staircase of rising bars climbing into warm light above a dark reflective floor, calm and disciplined mood',
                  'black, warm gold and amber'),
    'lit': ('liquidity (LIT) education: sweep and order block',
            'a bright gold chart sweeping sharply up into a glowing teal liquidity zone then reversing down toward a red zone, all over a dark reflective floor',
            'black, teal, gold and red'),
    'chart': ('chart analysis: structure, support and resistance',
              'a huge glowing golden 3D bar chart with a bright upward arrow, support and resistance bands, over a dark reflective floor with a soft golden horizon',
              'black, gold and white'),
    'basics': ('forex basics for beginners',
               'three huge glowing golden steps rising toward warm light, a bright upward chart beside them, encouraging beginner mood',
               'black, gold and teal'),
}

# Short prompt for the keyless Classic model (sana). The small free model
# follows short concrete prompts far better than the long external brief:
# one subject, one style, one palette, explicit bans. Keep it under ~70
# words and purely visual (no Persian title text inside the prompt).
# Visual target (admin sample 2026-12-28): cinematic black-and-gold
# finance poster — huge glowing golden 3D chart over a dark reflective
# floor, soft golden horizon glow, calm dark space for the headline, no
# people. Our headline panel sits on the RIGHT, so the golden subject is
# placed on the LEFT. The word "candlestick" is avoided (the small free
# model drew literal candles); say "3D bar chart" instead.
CLASSIC_PROMPT_TEMPLATE = (
    'Cinematic black and gold finance poster, wide 16:9: {scene}. '
    'The golden subject is huge and bright on the left side over a dark '
    'reflective floor, soft golden horizon glow, the right side is calm '
    'dark empty space for a headline. Style: premium 3D finance '
    'illustration, sharp details, dramatic contrast. '
    'Palette: {palette}. No people, no text, no logo, no watermark.'
)


def classic_prompt(title, subtitle='', hook=''):
    """Short topic-aware prompt tuned for the keyless Classic model."""
    try:
        import cover_art
        scene, badge, _palette = cover_art.detect_topic(title, subtitle, hook)
    except Exception:
        scene = 'chart'
    _topic, scene_desc, palette = TOPIC_PROMPTS.get(
        scene, ('chart analysis', 'a huge glowing golden 3D bar chart with a bright upward arrow over a dark reflective floor', 'black, gold and white'))
    return CLASSIC_PROMPT_TEMPLATE.format(scene=scene_desc, palette=palette)


def external_prompt(title, subtitle='', hook=''):
    """Build the topic-aware English prompt for the external provider."""
    try:
        import cover_art
        scene, badge, _palette = cover_art.detect_topic(title, subtitle, hook)
    except Exception:
        scene, badge = 'chart', 'تحلیل بازار فارکس'
    topic, scene_desc, palette = TOPIC_PROMPTS.get(
        scene, ('chart analysis', 'candlestick chart', 'dark green and gold'))
    focus = ' '.join(str(x or '').strip() for x in (hook, subtitle) if str(x or '').strip())
    mood = (focus[:110] + ' ') if focus else ''
    mood = (mood + 'trustworthy, educational, premium fintech poster').strip()
    return EXTERNAL_PROMPT_TEMPLATE.format(
        title=str(title or '')[:120], topic=topic,
        scene=scene_desc, palette=palette, mood=mood)


def overlay_cover_text(image_bytes, title, subtitle='', hook='', width=1200, height=630):
    """Set the bold Persian headline + hook on an external background image.

    The external model is asked for no text (AI text is unreliable); the
    real Persian title/hook are drawn here with the bundled Kufi font, on a
    dark translucent panel, plus the standard risk notice.
    """
    from PIL import Image, ImageDraw
    import cover_art
    img = Image.open(io.BytesIO(image_bytes)).convert('RGB')
    img = img.resize((width, height), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(img, 'RGBA')
    # Dark translucent panel on the right (RTL headline side).
    panel_w = int(width * 0.52)
    draw.rounded_rectangle([width - panel_w - 28, 28, width - 28, height - 80],
                           radius=24, fill=(4, 18, 14, 168), outline=(212, 175, 55), width=3)
    x_right = width - 64
    y = int(height * 0.16)
    title_clean = cover_art._clean(title) or cover_art._clean(hook) or 'تحلیل بازار فارکس'
    lines, title_font = [], cover_art._font(54, kufi=True)
    for size in (54, 48, 42, 36):
        title_font = cover_art._font(size, kufi=True)
        lines = cover_art._wrap(draw, title_clean, title_font, panel_w - 72, max_lines=3)
        if len(lines) <= 1 or len(lines[-1].split()) >= 2:
            break
    for line in lines:
        cover_art._draw_shadow_text(draw, (x_right, y), line, title_font, cover_art.WHITE)
        y += int(title_font.size * 1.28)
    hook_clean = cover_art._clean(hook)
    if hook_clean and hook_clean != title_clean:
        y += 14
        hook_font = cover_art._font(28, kufi=False)
        for hsize in (28, 26, 24, 22):
            hook_font = cover_art._font(hsize, kufi=False)
            hook_lines = cover_art._wrap(draw, hook_clean, hook_font,
                                         panel_w - 100, max_lines=2)
            if len(hook_lines) == 1 or len(hook_lines[-1].split()) >= 3:
                break
        for line in hook_lines:
            y = cover_art._chip(draw, x_right, y, line, hook_font) + 10
    elif subtitle:
        sub_font = cover_art._font(28, kufi=False)
        for line in cover_art._wrap(draw, subtitle, sub_font, panel_w - 72, max_lines=1):
            cover_art._draw_shadow_text(draw, (x_right, y + 6), line, sub_font,
                                        (190, 224, 205))
            y += 40
    notice_font = cover_art._font(22, kufi=False)
    notice = 'محتوای آموزشی - توصیه معاملاتی یا تضمین سود نیست'
    draw.rectangle([0, height - 52, width, height], fill=(0, 0, 0))
    cover_art._draw_shadow_text(draw, (width / 2, height - 26), notice, notice_font,
                                cover_art.GOLD, anchor='mm', shadow=None, offset=0)
    buf = io.BytesIO()
    img.convert('RGB').save(buf, format='JPEG', quality=88)
    return buf.getvalue()


def _external_api_key():
    return (os.environ.get('OPENAI_IMAGE_API_KEY')
            or os.environ.get('IMAGE_API_KEY')
            or '').strip()


def _external_base_url():
    return (os.environ.get('OPENAI_IMAGE_BASE_URL')
            or 'https://api.openai.com/v1').rstrip('/')


def _pollinations_api_key():
    return (os.environ.get('POLLINATIONS_API_KEY')
            or os.environ.get('POLLINATIONS_KEY')
            or '').strip()


def _http_get_bytes(url, headers=None, timeout=120):
    req = urllib.request.Request(
        url, headers={'User-Agent': 'ForexinContentAgent/1.0', **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


def _looks_like_image(data):
    # Cheap sanity check: real JPEG/PNG magic bytes (never trust a 402 JSON).
    if not data or len(data) < 1024:
        return False
    if data[:3] == b'\xff\xd8\xff':
        return True
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return True
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return True
    return False


def generate_cover_pollinations(title, subtitle='', hook='', timeout=150):
    # Generate one cover via Pollinations with the free account key.
    # Uses the OpenAI-compatible images endpoint with the cheapest good
    # free models first (see POLLINATIONS_FREE_MODELS). Falls through the
    # model list on any failure so one unavailable model never breaks the
    # cover. Returns JPEG/PNG bytes.
    key = _pollinations_api_key()
    if not key:
        raise RuntimeError('pollinations api key is not configured')
    prompt = external_prompt(title, subtitle, hook)
    models = [m.strip() for m in
              os.environ.get('POLLINATIONS_IMAGE_MODEL', '').split(',')
              if m.strip()] or list(POLLINATIONS_FREE_MODELS)
    last_error = None
    for model in models:
        try:
            body = json.dumps({
                'model': model,
                'prompt': prompt,
                'size': '1536x1024',
                'n': 1,
            }).encode('utf-8')
            request = urllib.request.Request(
                POLLINATIONS_BASE + '/v1/images/generations',
                data=body,
                headers={
                    'Authorization': 'Bearer ' + key,
                    'Content-Type': 'application/json',
                    'User-Agent': 'ForexinContentAgent/1.0',
                },
                method='POST',
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read())
            items = payload.get('data') or []
            if not items:
                raise RuntimeError('pollinations returned no image')
            first = items[0]
            if first.get('b64_json'):
                import base64
                data = base64.b64decode(first['b64_json'])
            elif first.get('url'):
                data = _http_get_bytes(first['url'], timeout=timeout)
            else:
                raise RuntimeError('pollinations returned neither data nor URL')
            if _looks_like_image(data):
                return data
            raise RuntimeError('pollinations returned non-image bytes')
        except Exception as exc:  # try the next free model
            last_error = exc
            continue
    raise RuntimeError('pollinations free models exhausted: %s' % (last_error,))


def generate_cover_pollinations_classic(title, subtitle='', hook='', timeout=120):
    # Keyless Pollinations Classic fallback (no account, no payment).
    # Rate-limited to roughly one image per 45 seconds per IP; a 402/429
    # response simply raises so the caller can fall back to the local
    # Pillow renderer. The classic endpoint may add a tiny watermark;
    # the caller crops the bottom edge before compositing text/logo.
    # The free sana model follows SHORT concrete prompts; the long external
    # brief produced off-topic scenes (people/candles) on this endpoint.
    prompt = classic_prompt(title, subtitle, hook)
    seed = random.Random(zlib.crc32((str(title) + '|' + str(hook)).encode('utf-8'))).randint(1, 999999)
    query = urllib.parse.urlencode({
        'width': 1024, 'height': 576, 'nologo': 'true', 'seed': seed,
        'model': 'sana', 'enhance': 'true',
    })
    url = '%s/prompt/%s?%s' % (
        POLLINATIONS_CLASSIC_BASE, urllib.parse.quote(prompt[:1500]), query)
    last_error = None
    for attempt in range(2):
        _classic_pace()
        try:
            data = _http_get_bytes(url, timeout=timeout)
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code in (402, 429) and attempt == 0:
                continue  # one paced retry, then the caller falls back
            raise
        if _looks_like_image(data):
            return data
        last_error = RuntimeError('pollinations classic returned non-image bytes')
        break
    raise RuntimeError('pollinations classic failed: %s' % (last_error,))


def _classic_image_acceptable(image_bytes):
    """Reject obviously broken Classic results before compositing.

    Cheap Pillow checks only (no extra service): the image must open, be
    at least 640px wide, and not be nearly flat/blank. Anything suspicious
    returns False so generate_cover falls back to the local renderer
    instead of publishing a weak AI background.
    """
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(image_bytes)).convert('RGB')
    except Exception:
        return False
    if img.size[0] < 640 or img.size[1] < 360:
        return False
    small = img.resize((64, 36))
    pixels = list(small.get_flattened_data())
    if not pixels:
        return False
    means = [sum(c[i] for c in pixels) / len(pixels) for i in range(3)]
    variance = sum((c[0] - means[0]) ** 2 + (c[1] - means[1]) ** 2
                   + (c[2] - means[2]) ** 2 for c in pixels) / len(pixels)
    luminance = [0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2] for c in pixels]
    mean_lum = sum(luminance) / len(luminance)
    bright_fraction = sum(1 for x in luminance if x > 70) / len(luminance)
    # Reject near-black/empty frames: the free model sometimes returns an
    # almost blank dark image. A usable poster background needs a visible
    # subject, so require a sane mean brightness and some bright pixels.
    if mean_lum < 30.0 or mean_lum > 242.0:
        return False
    if bright_fraction < 0.12:
        return False
    return variance > 250.0


def _crop_bottom_watermark(image_bytes, width=1200, height=630):
    # Crop the classic endpoint bottom watermark strip, then resize.
    # Crop (not stretch) to the target aspect so the chart is never distorted.
    from PIL import Image
    img = Image.open(io.BytesIO(image_bytes)).convert('RGB')
    w, h = img.size
    keep_h = max(8, int(h * 0.94))
    img = img.crop((0, 0, w, keep_h))
    target_ratio = width / float(height)
    current_ratio = img.size[0] / float(img.size[1])
    if current_ratio > target_ratio:
        new_w = int(img.size[1] * target_ratio)
        left = max(0, (img.size[0] - new_w) // 2)
        img = img.crop((left, 0, left + new_w, img.size[1]))
    elif current_ratio < target_ratio:
        new_h = int(img.size[0] / target_ratio)
        top = max(0, (img.size[1] - new_h) // 2)
        img = img.crop((0, top, img.size[0], top + new_h))
    img = img.resize((width, height), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format='JPEG', quality=88)
    return buf.getvalue()


def generate_cover_external(title, subtitle='', hook='', timeout=120):
    """Generate one cover via an OpenAI-compatible image API. Returns JPEG bytes."""
    key = _external_api_key()
    if not key:
        raise RuntimeError('external image API key is not configured')
    prompt = external_prompt(title, subtitle, hook)
    body = json.dumps({
        'model': os.environ.get('OPENAI_IMAGE_MODEL', 'gpt-image-1'),
        'prompt': prompt,
        'size': '1536x1024',
        'n': 1,
    }).encode('utf-8')
    request = urllib.request.Request(
        _external_base_url() + '/images/generations',
        data=body,
        headers={
            'Authorization': 'Bearer ' + key,
            'Content-Type': 'application/json',
            'User-Agent': 'ForexinContentAgent/1.0',
        },
        method='POST',
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read())
    items = payload.get('data') or []
    if not items:
        raise RuntimeError('external image API returned no image')
    first = items[0]
    if first.get('b64_json'):
        import base64
        return base64.b64decode(first['b64_json'])
    url = first.get('url', '')
    if not url:
        raise RuntimeError('external image API returned neither data nor URL')
    req = urllib.request.Request(url, headers={'User-Agent': 'ForexinContentAgent/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


def _load_font(size, latin=False):
    from PIL import ImageFont
    here = os.path.dirname(os.path.abspath(__file__))
    bundled = os.path.join(here, 'assets', 'fonts', 'NotoSansArabic-Bold.ttf')
    candidates = [bundled,
                  '/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf',
                  '/usr/share/fonts/truetype/noto/NotoKufiArabic-Bold.ttf',
                  '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf']
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    try:
        return ImageFont.truetype('NotoSansArabic-Bold.ttf', size)
    except Exception:
        pass
    return ImageFont.load_default()


def _clean_cover_text(text):
    """Font-safe cover text, glyph-verified (see cover_art._clean).

    Both bundled fonts lack Latin letters, '+', '()', '%' and '/'; Kufi
    also lacks ':', '-', '.' and '!'. Map to present glyphs/words only:
    ':' -> '؛', '%' -> '٪', decimal '.' -> '٫', '+' -> 'مثبت', Latin
    tokens dropped — never a tofu box, never fused numbers.
    """
    t = str(text or '')
    t = t.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹', '0123456789'))
    t = t.translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    t = t.replace('«', ' ').replace('»', ' ').replace('“', ' ').replace('”', ' ')
    t = t.replace('"', ' ')
    t = t.replace('—', ' ').replace('–', ' ').replace('ـ', '')
    t = t.replace('…', '۔۔۔')
    t = re.sub(r'\+\s*(?=\d)', 'مثبت ', t)
    t = t.replace('+', ' ')
    t = t.replace('(', '').replace(')', '')
    t = t.replace('%', '٪')
    t = t.replace(':', '؛').replace('-', ' ')
    t = t.replace('!', '۔')
    t = re.sub(r'(?<=\d)\.(?=\d)', '٫', t)
    t = t.replace('.', '۔')
    t = re.sub(r'[A-Za-z]+', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t.rstrip(' ؛۔')


def _draw_rtl_text(draw, xy, text, font, fill, anchor='ra'):
    """Draw Persian text shaped RTL so glyphs never render as boxes."""
    try:
        draw.text(xy, text, font=font, fill=fill, anchor=anchor,
                  direction='rtl', language='fa')
    except Exception:
        draw.text(xy, text, font=font, fill=fill, anchor=anchor)


def _wrap_persian(draw, text, font, max_width):
    words = _clean_cover_text(text).split()
    lines, current = [], ''
    for word in words:
        trial = (current + ' ' + word).strip()
        try:
            width = draw.textlength(trial, font=font)
        except Exception:
            width = len(trial) * 20
        if current and width > max_width:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    if len(lines) > 3:
        lines = lines[:3]
        lines[-1] = lines[-1].rstrip(' .،؛:؟!') + '...'
        while lines[-1] and ' ' in lines[-1]:
            try:
                width = draw.textlength(lines[-1], font=font)
            except Exception:
                width = len(lines[-1]) * 20
            if width <= max_width:
                break
            lines[-1] = lines[-1].rsplit(' ', 1)[0].rstrip(' .،؛:؟!') + '...'
    return lines


def _draw_candles(draw, rng, x0, y0, x1, y1, count=14):
    span = x1 - x0
    step = span / max(count, 1)
    base = y0 + (y1 - y0) * 0.62
    price = base
    for i in range(count):
        cx = x0 + step * i + step / 2
        drift = rng.uniform(-1, 1.15)
        price -= drift * (y1 - y0) * 0.055
        price = max(y0 + 14, min(y1 - 14, price))
        body_h = rng.uniform(18, 52)
        up = drift >= 0
        color = (46, 204, 140) if up else (235, 96, 96)
        top = price - body_h / 2
        bottom = price + body_h / 2
        wick_top = top - rng.uniform(6, 16)
        wick_bottom = bottom + rng.uniform(6, 16)
        draw.line([(cx, wick_top), (cx, wick_bottom)], fill=color, width=3)
        half = max(5, step * 0.26)
        draw.rectangle([cx - half, top, cx + half, bottom], fill=color)


def generate_cover_local(title, subtitle='', width=1200, height=630, hook=''):
    """Render a topic-illustrated branded cover locally with Pillow.

    The illustration scene, palette and badge are chosen from the title /
    subtitle / hook topic (see cover_art.py); the headline is set in the
    bold Kufi Persian display font with a highlighted hook chip.
    """
    try:
        import cover_art
        return cover_art.render_illustrated_cover(
            title, subtitle, hook, width=width, height=height)
    except Exception:
        pass
    from PIL import Image, ImageDraw, ImageFilter

    rng = random.Random(20261226)
    img = Image.new('RGB', (width, height), (7, 32, 26))
    draw = ImageDraw.Draw(img, 'RGBA')

    # Vertical brand gradient (dark green -> deep teal).
    for y in range(height):
        ratio = y / max(height - 1, 1)
        r = int(7 + (4 - 7) * ratio)
        g = int(32 + (26 - 32) * ratio)
        b = int(26 + (38 - 26) * ratio)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Soft golden glow behind the chart area.
    glow = Image.new('RGB', (width, height), (0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    glow_draw.ellipse([width * 0.42, -height * 0.35, width * 1.05, height * 0.55],
                      fill=(58, 44, 10))
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    img = Image.blend(img, Image.composite(glow, img, glow.convert('L')), 0.55)
    draw = ImageDraw.Draw(img, 'RGBA')

    # Faint grid.
    for gx in range(0, width, 100):
        draw.line([(gx, 0), (gx, height)], fill=(255, 255, 255, 14), width=1)
    for gy in range(0, height, 100):
        draw.line([(0, gy), (width, gy)], fill=(255, 255, 255, 14), width=1)

    # Gold frame.
    draw.rectangle([14, 14, width - 15, height - 15], outline=(212, 175, 55), width=3)

    # Abstract candlestick chart (decorative only, no fake market data claim).
    _draw_candles(draw, rng, int(width * 0.06), int(height * 0.16),
                  int(width * 0.94), int(height * 0.52), count=16)

    # Brand label is the official circular logo (composited after rendering
    # so the shadow/alpha blending is clean). See brand_logo.py.

    # Persian title block (right-aligned, safe area).
    title_font = _load_font(52)
    lines = _wrap_persian(draw, title, title_font, width - 140)
    y = int(height * 0.58)
    for line in lines:
        _draw_rtl_text(draw, (width - 70, y), line, title_font, (245, 248, 246), anchor='ra')
        y += 64
    if subtitle:
        sub_font = _load_font(30)
        for line in _wrap_persian(draw, subtitle, sub_font, width - 140)[:1]:
            _draw_rtl_text(draw, (width - 70, y + 4), line, sub_font, (176, 214, 196), anchor='ra')
            y += 42

    # Risk notice strip.
    notice_font = _load_font(24)
    notice = 'محتوای آموزشی - توصیه معاملاتی یا تضمین سود نیست'
    draw.rectangle([0, height - 52, width, height], fill=(0, 0, 0))
    try:
        _draw_rtl_text(draw, (width / 2, height - 26), notice, notice_font,
                       (212, 175, 55), anchor='mm')
    except Exception:
        _draw_rtl_text(draw, (70, height - 40), notice, notice_font, (212, 175, 55))

    # Composite the official circular logo in the top-left safe corner.
    try:
        import brand_logo as _brand
        img = _brand.overlay_on_pil_image(img, corner='top-left', fraction=0.17)
    except Exception:
        pass
    buffer = io.BytesIO()
    img.convert('RGB').save(buffer, format='JPEG', quality=88)
    return buffer.getvalue()


def generate_cover(title, subtitle='', hook=''):
    """Generate a real cover image. Returns (jpeg_bytes, provider_name)."""
    free_only = os.environ.get('CONTENT_FREE_ONLY', '1').strip() not in ('0', 'false', 'False')
    # Free AI path 1: Pollinations with the admin's account key. Allowed in
    # free-only mode ONLY when POLLINATIONS_FREE_ONLY_KEY=1 confirms the key
    # is a zero-cost/budget-capped key the admin chose to enable; otherwise a
    # key alone never spends Pollen silently.
    if _pollinations_api_key() and os.environ.get(
            'POLLINATIONS_FREE_ONLY_KEY', '').strip() in ('1', 'true', 'True'):
        try:
            data = generate_cover_pollinations(title, subtitle, hook)
            if data:
                try:
                    data = overlay_cover_text(data, title, subtitle, hook)
                except Exception:
                    pass
                try:
                    import brand_logo as _brand
                    data = _brand.branded_cover_bytes(data)
                except Exception:
                    pass
                return data, PROVIDER_POLLINATIONS
        except Exception:
            pass  # fall through to the keyless classic endpoint
    # Free AI path 2: keyless Pollinations Classic (no key, no account).
    # On by default in free-only mode; POLLINATIONS_CLASSIC=0 disables it.
    # Rate-limited (about 1 image / 45s per IP) and may carry a small
    # watermark; any failure falls back to the local renderer below.
    if free_only and os.environ.get('POLLINATIONS_CLASSIC', '1').strip() not in ('0', 'false', 'False'):
        try:
            data = generate_cover_pollinations_classic(title, subtitle, hook)
            if data and _classic_image_acceptable(data):
                try:
                    data = _crop_bottom_watermark(data)
                except Exception:
                    pass
                try:
                    data = overlay_cover_text(data, title, subtitle, hook)
                except Exception:
                    pass
                try:
                    import brand_logo as _brand
                    data = _brand.branded_cover_bytes(data)
                except Exception:
                    pass
                return data, PROVIDER_POLLINATIONS_CLASSIC
        except Exception:
            pass  # rate-limited or offline: local renderer below
    if _external_api_key() and not free_only:
        try:
            data = generate_cover_external(title, subtitle, hook)
            if data:
                try:
                    data = overlay_cover_text(data, title, subtitle, hook)
                except Exception:
                    pass
                try:
                    import brand_logo as _brand
                    data = _brand.branded_cover_bytes(data)
                except Exception:
                    pass
                return data, PROVIDER_EXTERNAL
        except Exception:
            pass  # fall through to the always-available local renderer
    return generate_cover_local(title, subtitle, hook=hook), PROVIDER_LOCAL


def cover_status():
    """Report which provider would be used, without exposing any secret."""
    free_only = os.environ.get('CONTENT_FREE_ONLY', '1').strip() not in ('0', 'false', 'False')
    if _pollinations_api_key() and os.environ.get(
            'POLLINATIONS_FREE_ONLY_KEY', '').strip() in ('1', 'true', 'True'):
        return {'provider': PROVIDER_POLLINATIONS,
                'mode': 'pollinations_key_budget_capped'}
    if free_only and os.environ.get('POLLINATIONS_CLASSIC', '1').strip() not in ('0', 'false', 'False'):
        return {'provider': PROVIDER_POLLINATIONS_CLASSIC,
                'mode': 'pollinations_classic_keyless'}
    if _external_api_key() and not free_only:
        return {'provider': PROVIDER_EXTERNAL, 'mode': 'external_api_configured'}
    return {'provider': PROVIDER_LOCAL, 'mode': 'local_pillow_no_secret_required'}
