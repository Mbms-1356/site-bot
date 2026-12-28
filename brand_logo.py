"""Circular Forexin.Turkaslani brand logo overlay for every visual output.

The official circular logo lives in ``assets/brand-logo-circle.png``
(transparent circular PNG). This module composites it professionally onto:

- generated covers (``cover_generator``),
- reel source images (``reel_renderer`` via Pillow pre-compositing),
- session cards (``session_publisher``),
- any other Pillow image through :func:`overlay_on_image`.

Placement rules (safe areas, never covering the headline/subtitles):
- covers (landscape): top-left corner, ~12% of width, with soft shadow;
- reels (portrait 720x1280): top corner, above the subtitle safe area;
- session cards: top corner on a darkened band if needed.

All functions are best-effort: if Pillow or the asset is unavailable they
return the original bytes unchanged, so generation never breaks because of
the logo.
"""
import io
import os

_LOGO_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          'assets', 'brand-logo-circle.png')
_LOGO_SMALL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                'assets', 'brand-logo-circle-small.png')
_cache = {}


def logo_available():
    return os.path.exists(_LOGO_PATH)


def _load_logo():
    if 'logo' not in _cache:
        from PIL import Image
        _cache['logo'] = Image.open(_LOGO_PATH).convert('RGBA')
    return _cache['logo'].copy()


def has_brand_logo(img, threshold=22.0):
    """True when the official circular logo is already composited on img.

    Compares the opaque logo pixels against both top corners at the sizes
    used by charts (0.12), covers (0.17) and reels (0.22). Pure Pillow,
    best-effort: any failure returns False so normal overlay behaviour is
    preserved. This prevents a second logo on images that already carry
    the brand mark (for example a generated cover reused as reel input).
    """
    if img is None or not logo_available():
        return False
    try:
        from PIL import Image
        base = img.convert('RGB')
        w, h = base.size
        margin = max(10, int(w * 0.035))
        for fraction in (0.12, 0.14, 0.17, 0.20, 0.22, 0.26):
            size = max(48, int(w * fraction))
            if size >= w or size >= h:
                continue
            logo = _load_logo().resize((size, size), Image.Resampling.LANCZOS)
            px_logo = logo.convert('RGB').load()
            px_alpha = logo.getchannel('A').load()
            step = 2 if size > 200 else 1
            for x0 in (margin, w - size - margin):
                y0 = margin
                px_r = base.crop((x0, y0, x0 + size, y0 + size)).load()
                total = 0
                count = 0
                for yy in range(0, size, step):
                    for xx in range(0, size, step):
                        if px_alpha[xx, yy] > 200:
                            r1, g1, b1 = px_r[xx, yy][:3]
                            r2, g2, b2 = px_logo[xx, yy][:3]
                            total += abs(r1 - r2) + abs(g1 - g2) + abs(b1 - b2)
                            count += 1
                if count >= 200 and (total / count) / 3.0 < threshold:
                    return True
        return False
    except Exception:
        return False


def _paste_with_shadow(base, logo_rgba, box):
    """Paste logo_rgba into base at box=(x,y) with a soft drop shadow."""
    from PIL import Image, ImageFilter
    x, y = box
    size = logo_rgba.size[0]
    # soft shadow
    shadow = Image.new('RGBA', base.size, (0, 0, 0, 0))
    sh = Image.new('RGBA', (size, size), (0, 0, 0, 120))
    # circular shadow matching the logo circle
    from PIL import ImageDraw
    d = ImageDraw.Draw(sh)
    d.ellipse((2, 2, size - 3, size - 3), fill=(0, 0, 0, 110))
    shadow.alpha_composite(sh, (x + 4, y + 6))
    shadow = shadow.filter(ImageFilter.GaussianBlur(6))
    base.alpha_composite(shadow)
    base.alpha_composite(logo_rgba, (x, y))


def overlay_on_image(image_bytes, corner='top-left', fraction=0.17, margin_ratio=0.035):
    """Composite the circular logo onto arbitrary image bytes. Returns JPEG bytes.

    corner: 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right'
    fraction: logo diameter as a fraction of the image width.
    Falls back to the original bytes on any failure.
    """
    if not image_bytes or not logo_available():
        return image_bytes
    try:
        from PIL import Image
        base = Image.open(io.BytesIO(image_bytes)).convert('RGBA')
        w, h = base.size
        if has_brand_logo(base):
            return image_bytes
        size = max(48, int(w * fraction))
        margin = max(10, int(w * margin_ratio))
        logo = _load_logo().resize((size, size), Image.Resampling.LANCZOS)
        if corner == 'top-left':
            x, y = margin, margin
        elif corner == 'top-right':
            x, y = w - size - margin, margin
        elif corner == 'bottom-left':
            x, y = margin, h - size - margin
        else:  # bottom-right
            x, y = w - size - margin, h - size - margin
        _paste_with_shadow(base, logo, (x, y))
        out = io.BytesIO()
        base.convert('RGB').save(out, format='JPEG', quality=90)
        return out.getvalue()
    except Exception:
        return image_bytes


def overlay_on_pil_image(img, corner='top-left', fraction=0.17, margin_ratio=0.035):
    """Composite the logo onto an open Pillow image in-place. Returns the image."""
    if img is None or not logo_available():
        return img
    try:
        from PIL import Image
        base = img.convert('RGBA') if img.mode != 'RGBA' else img
        w, h = base.size
        if has_brand_logo(base):
            return img
        size = max(48, int(w * fraction))
        margin = max(10, int(w * margin_ratio))
        logo = _load_logo().resize((size, size), Image.Resampling.LANCZOS)
        if corner == 'top-left':
            x, y = margin, margin
        elif corner == 'top-right':
            x, y = w - size - margin, margin
        elif corner == 'bottom-left':
            x, y = margin, h - size - margin
        else:
            x, y = w - size - margin, h - size - margin
        _paste_with_shadow(base, logo, (x, y))
        return base
    except Exception:
        return img


def branded_cover_bytes(jpeg_bytes):
    """Logo placement for 1200x630 covers: top-left, clear of the Persian title."""
    return overlay_on_image(jpeg_bytes, corner='top-left', fraction=0.12)


def branded_reel_image_bytes(image_bytes):
    """Logo placement for portrait reel sources: top-right (away from captions)."""
    return overlay_on_image(image_bytes, corner='top-right', fraction=0.22)


def branded_chart_bytes(image_bytes):
    """Logo placement for TradingView chart screenshots (trade reports).

    Master-prompt rule: one edited image with the circular logo as a small
    badge (~12% of chart width) in the corner with the least content, never
    covering the right price axis or the candles. For wide screenshots the
    top-left corner is the safe spot (the axis lives on the right). Falls
    back to the original bytes on any failure, and is a no-op when the
    chart already carries the brand logo.
    """
    return overlay_on_image(image_bytes, corner='top-left', fraction=0.12)
