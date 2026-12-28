"""Real cover generation for the Forexin content bot (manual delivery only).

The generated image is a review asset only: it is stored in the private
staging repository and delivered to the admin's private chat. It is never
published anywhere by the bot.

Provider order:
1. External AI image service, only when its API key is configured
   (``OPENAI_IMAGE_API_KEY`` or ``IMAGE_API_KEY``). Optional and off by default.
2. Local Pillow render (always available, no secret required): branded
   1200x630 cover with an abstract candlestick chart, Persian title text,
   and the standard educational risk notice.

Both paths return real JPEG bytes that pass ``verify_image_bytes``.
"""
import io
import json
import os
import random
import re
import urllib.error
import urllib.parse
import urllib.request

PROVIDER_LOCAL = 'local-pillow'
PROVIDER_EXTERNAL = 'external-api'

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
             'a large protective shield with a glowing check mark hovering above a thin red stop-loss line, small risk gauge elements, calm confident mood',
             'deep green and gold'),
    'journal': ('trading journal and review habit',
                'an open premium notebook with a ticked checklist, a fountain pen and soft desk light, organized calm workspace mood',
                'warm dark brown and gold'),
    'session': ('market sessions timing (London, New York, Frankfurt, Tokyo)',
                'a large elegant clock face with glowing session arcs for London and New York overlap, world-time rings, dynamic morning-market mood',
                'deep navy blue and gold'),
    'news': ('economic calendar and news awareness',
             'a calendar page with a ringing announcement bell and two highlighted event days, alert but calm mood, no readable text',
             'deep plum red and gold'),
    'scenario': ('trading scenario planning (main and alternative plan)',
                 'a branching fork of two glowing chart paths from one origin point, green main route and red alternative route, decision-making mood',
                 'deep violet and gold'),
    'psychology': ('trading psychology and emotional discipline',
                  'a calm human head silhouette in profile containing a steady small candlestick chart, serene focused mood, soft warm light',
                  'warm amber and gold'),
    'lit': ('liquidity (LIT) education: sweep and order block',
            'price action sweeping up into a glowing teal liquidity pool zone then reversing sharply down toward a red order-block zone, educational diagram mood, no readable numbers',
            'deep teal and gold'),
    'chart': ('chart analysis: structure, support and resistance',
              'a clean candlestick chart with highlighted support and resistance bands and a golden trend line, analytical precise mood',
              'dark green and gold'),
    'basics': ('forex basics for beginners',
               'three ascending learning steps/platform blocks with a small candlestick chart rising beside them, encouraging beginner-friendly mood',
               'dark teal and gold'),
}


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
    """Font-safe cover text: the bundled font lacks ؟/…/+/() glyphs (boxes).

    Mirrors reel_renderer._clean_text so written outputs never show squares.
    """
    t = str(text or '')
    t = t.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹', '0123456789'))
    t = t.translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    # Quote marks render as box glyphs in the bundled fonts: drop them.
    t = t.replace('«', ' ').replace('»', ' ').replace('“', ' ').replace('”', ' ')
    t = t.replace('"', ' ')
    t = t.replace('—', '-').replace('–', '-').replace('ـ', '')
    t = t.replace('…', '...')
    t = t.replace('+', 'و').replace('(', '').replace(')', '').replace('؟', '-')
    return re.sub(r'\s+', ' ', t).strip()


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
    if _external_api_key() and not free_only:
        return {'provider': PROVIDER_EXTERNAL, 'mode': 'external_api_configured'}
    return {'provider': PROVIDER_LOCAL, 'mode': 'local_pillow_no_secret_required'}
