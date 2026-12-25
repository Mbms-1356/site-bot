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
EXTERNAL_PROMPT_TEMPLATE = (
    'Professional forex education cover art about "{title}", dark green and gold '
    'palette, abstract candlestick chart, modern financial background, clean '
    'composition with empty space for a headline, no text, no numbers, no logo, '
    'no watermark, no buy or sell signal, no profit promise'
)


def _external_api_key():
    return (os.environ.get('OPENAI_IMAGE_API_KEY')
            or os.environ.get('IMAGE_API_KEY')
            or '').strip()


def _external_base_url():
    return (os.environ.get('OPENAI_IMAGE_BASE_URL')
            or 'https://api.openai.com/v1').rstrip('/')


def generate_cover_external(title, timeout=120):
    """Generate one cover via an OpenAI-compatible image API. Returns JPEG bytes."""
    key = _external_api_key()
    if not key:
        raise RuntimeError('external image API key is not configured')
    prompt = EXTERNAL_PROMPT_TEMPLATE.format(title=str(title)[:120])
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
    t = t.replace('«', '"').replace('»', '"').replace('“', '"').replace('”', '"')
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


def generate_cover_local(title, subtitle='', width=1200, height=630):
    """Render a branded cover locally with Pillow. Returns JPEG bytes."""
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


def generate_cover(title, subtitle=''):
    """Generate a real cover image. Returns (jpeg_bytes, provider_name)."""
    if _external_api_key():
        try:
            data = generate_cover_external(title)
            if data:
                try:
                    import brand_logo as _brand
                    data = _brand.branded_cover_bytes(data)
                except Exception:
                    pass
                return data, PROVIDER_EXTERNAL
        except Exception:
            pass  # fall through to the always-available local renderer
    return generate_cover_local(title, subtitle), PROVIDER_LOCAL


def cover_status():
    """Report which provider would be used, without exposing any secret."""
    if _external_api_key():
        return {'provider': PROVIDER_EXTERNAL, 'mode': 'external_api_configured'}
    return {'provider': PROVIDER_LOCAL, 'mode': 'local_pillow_no_secret_required'}
