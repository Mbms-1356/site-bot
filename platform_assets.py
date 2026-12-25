"""Real per-platform image variants from one source image.

The content package declares the standard sizes (website 1200x630,
Instagram portrait 1080x1350, Instagram square 1080x1080, reels/story
1080x1920, YouTube thumbnail 1280x720). This module actually renders
those files from the user's own image: the whole source stays visible
on a blurred, darkened background (never centre-cropped), and the
brand logo is composited only when the source does not already carry
it. All outputs are private review assets, delivered to the admin chat
only; nothing is published automatically.
"""
import io

GOLD = (212, 175, 55)

PLATFORM_SIZES = {
    'website_cover': (1200, 630),
    'instagram_portrait': (1080, 1350),
    'instagram_square': (1080, 1080),
    'reels_story': (1080, 1920),
    'youtube_thumbnail': (1280, 720),
}


def render_platform_image(image_bytes, width, height, source_has_logo=None):
    """Blur-fill contain: whole source visible, exact output size."""
    from PIL import Image, ImageDraw, ImageFilter
    src = Image.open(io.BytesIO(image_bytes)).convert('RGB')
    sw, sh = src.size
    # Detect the logo on the *source* before any resize/paste moves it away
    # from the corners: a branded upload must never receive a second logo.
    if source_has_logo is None:
        try:
            import brand_logo
            source_has_logo = bool(brand_logo.has_brand_logo(src))
        except Exception:
            source_has_logo = False
    if (sw, sh) == (width, height):
        return image_bytes
    target_ratio = width / max(height, 1)
    ratio = sw / max(sh, 1)
    bg = src.resize((width, height), Image.Resampling.LANCZOS)
    bg = bg.filter(ImageFilter.GaussianBlur(28))
    bg = bg.point(lambda v: int(v * 0.55))
    if ratio > target_ratio:
        fg_w, fg_h = width, max(int(width / ratio), 1)
    else:
        fg_h, fg_w = height, max(int(height * ratio), 1)
    fg = src.resize((fg_w, fg_h), Image.Resampling.LANCZOS)
    frame = ImageDraw.Draw(fg)
    frame.rectangle([0, 0, fg_w - 1, fg_h - 1], outline=GOLD,
                    width=max(2, min(fg_w, fg_h) // 240))
    bg.paste(fg, ((width - fg_w) // 2, (height - fg_h) // 2))
    if not source_has_logo:
        try:
            import brand_logo
            if not brand_logo.has_brand_logo(bg):
                corner = 'top-right' if height > width else 'top-left'
                bg = brand_logo.overlay_on_pil_image(bg, corner=corner, fraction=0.16)
        except Exception:
            pass
    out = io.BytesIO()
    bg.convert('RGB').save(out, format='JPEG', quality=88)
    return out.getvalue()


def render_platform_set(image_bytes, source_has_logo=None):
    """Render every declared platform size. Returns {name: jpeg_bytes}."""
    if not image_bytes:
        return {}
    rendered = {}
    for name, (width, height) in PLATFORM_SIZES.items():
        try:
            rendered[name] = render_platform_image(
                image_bytes, width, height, source_has_logo=source_has_logo)
        except Exception:
            continue
    return rendered
