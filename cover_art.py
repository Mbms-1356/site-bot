"""Topic-aware cover illustration engine (Pillow only, no external service).

The user asked for content illustration on covers: instead of a plain green
page, each cover draws a small scene that matches the article topic
(risk shield, journal notebook, session clock, scenario fork, candle chart,
checklist...), with its own palette, a bold Persian headline in the bundled
Kufi display font, a highlighted hook chip, and the risk notice. Selection
is deterministic keyword matching on title+subtitle+hook, so the same topic
always yields the same illustration style. All outputs are private review
assets delivered to the admin chat only; nothing is published automatically.
"""
import io
import math
import os
import random
import re

FONTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets', 'fonts')
KUFIBOLD = os.path.join(FONTS_DIR, 'NotoKufiArabic-ExtraBold.ttf')
SANSBOLD = os.path.join(FONTS_DIR, 'NotoSansArabic-Bold.ttf')

GOLD = (212, 175, 55)
CREAM = (248, 244, 231)
WHITE = (255, 255, 255)
INK = (8, 22, 18)


def _font(size, kufi=True):
    from PIL import ImageFont
    candidates = [KUFIBOLD, '/usr/share/fonts/truetype/noto/NotoKufiArabic-ExtraBold.ttf',
                  '/usr/share/fonts/truetype/noto/NotoKufiArabic-Bold.ttf'] if kufi else []
    candidates += [SANSBOLD, '/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf',
                   '/usr/share/fonts/truetype/noto/NotoKufiArabic-Bold.ttf']
    for path in candidates:
        if path and os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _clean(text):
    # Kufi DISPLAY font safety, glyph-verified with fontTools cmap.
    # Present in Kufi: ؟ ، ؛ ٪ ٫ ZWNJ, digits, Arabic letters.
    # Missing in Kufi (render as tofu boxes): :, +, (, ), %, -, /, «»,
    # —, –, ., ! and ALL Latin letters. So every missing symbol is mapped
    # to a present glyph or a word — never left to render as a box:
    #   ':' -> '؛'   '-' -> ' '   '.' (decimal) -> '٫'   '%' -> '٪'
    #   '+' -> ' + ' is still a box in Kufi, so '+' before a number/word
    #   becomes the word 'مثبت' and a standalone '+' is dropped.
    #   Latin words (BTCUSDT, XAUUSD...) cannot render in Kufi at all:
    #   they are dropped from the DISPLAY headline (the Sans hook/subtitle
    #   keeps them via _clean_sans only if that font gains Latin glyphs;
    #   both bundled fonts lack Latin, so Latin is transliterated-safe:
    #   removed here, kept nowhere as a box).
    t = str(text or '')
    t = t.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹', '0123456789'))
    t = t.translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    t = t.replace('«', ' ').replace('»', ' ').replace('“', ' ').replace('”', ' ')
    t = t.replace('"', ' ')
    t = t.replace('—', ' ').replace('–', ' ').replace('ـ', '')
    t = t.replace('…', '۔۔۔')
    # '+' has NO glyph in Kufi: '+1.5R' -> 'مثبت 1٫5' (R is Latin, dropped
    # below); a bare '+' between words is dropped, never fused to 'و'.
    t = re.sub(r'\+\s*(?=\d)', 'مثبت ', t)
    t = t.replace('+', ' ')
    t = t.replace('(', '').replace(')', '')
    t = t.replace('%', '٪')
    t = t.replace(':', '؛').replace('-', ' ')
    t = t.replace('!', '۔')
    t = re.sub(r'(?<=\d)\.(?=\d)', '٫', t)
    t = t.replace('.', '۔')
    # Latin letters have no Kufi glyph: drop whole Latin tokens so the
    # headline never shows boxes (numbers and Persian words remain).
    t = re.sub(r'[A-Za-z]+', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t.rstrip(' ؛۔')
def _clean_sans(text):
    # Sans font safety, glyph-verified: present ؟ : - . ! «» ، ؛ ٪ ZWNJ,
    # digits. Missing: +, (, ), %, /, —, – and ALL Latin letters.
    # Same policy: '+' -> 'مثبت' before numbers, '%' -> '٪', Latin dropped,
    # everything else kept natural.
    t = str(text or '')
    t = t.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹', '0123456789'))
    t = t.translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    t = t.replace('“', ' ').replace('”', ' ').replace('"', ' ')
    t = t.replace('—', ' ').replace('–', ' ').replace('ـ', '')
    t = t.replace('…', '۔۔۔')
    t = re.sub(r'\+\s*(?=\d)', 'مثبت ', t)
    t = t.replace('+', ' ')
    t = t.replace('(', '').replace(')', '')
    t = t.replace('%', '٪')
    t = re.sub(r'[A-Za-z]+', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t.rstrip(' مثبت' if False else ' +')
def _draw_rtl(draw, xy, text, font, fill, anchor='ra'):
    # Raqm-shaped RTL draw: correct joining, ZWNJ and bidi ordering.
    try:
        draw.text(xy, text, font=font, fill=fill, anchor=anchor,
                  direction='rtl', language='fa')
    except Exception:
        draw.text(xy, text, font=font, fill=fill, anchor=anchor)
# --------------------------------------------------------------------------
# Topic detection: scene key, badge text, palette
# --------------------------------------------------------------------------

TOPICS = [
    # (scene, badge, keywords, palette(top, bottom, accent, accent2))
    ('risk', 'مدیریت ریسک', ('ریسک', 'حد ضرر', 'ابطال', 'حجم معامله', 'سرمایه', 'استاپ'),
     ((12, 10, 6), (24, 18, 8), (46, 204, 140), GOLD)),
    ('journal', 'ژورنال معاملاتی', ('ژورنال', 'ثبت', 'دفترچه', 'یادداشت', 'مرور'),
     ((16, 12, 6), (34, 24, 10), GOLD, (255, 213, 128))),
    ('session', 'سشن‌های بازار', ('سشن', 'لندن', 'نیویورک', 'فرانکفورت', 'توکیو', 'بازار باز', 'کلوز'),
     ((6, 10, 22), (14, 14, 10), (86, 180, 255), GOLD)),
    ('news', 'تقویم اقتصادی', ('خبر', 'تقویم', 'تورم', 'نرخ بهره', 'بانک مرکزی', 'داده'),
     ((20, 8, 16), (30, 14, 10), (255, 122, 140), GOLD)),
    ('scenario', 'سناریو و برنامه', ('سناریو', 'برنامه', 'استراتژی', 'پلن', 'جایگزین'),
     ((14, 10, 24), (22, 16, 10), (167, 139, 250), GOLD)),
    ('psychology', 'روان‌شناسی معامله‌گر', ('روان', 'احساس', 'ترس', 'طمع', 'فومو', 'صبر', 'انضباط', 'ذهن'),
     ((18, 12, 6), (40, 26, 10), (255, 171, 64), GOLD)),
    # Badge stays pure Persian: Latin letters render as boxes in the display font.
    ('lit', 'آموزش نقدینگی', ('lit', 'لیکوییدیتی', 'نقدینگی', 'اوردر بلاک', 'ایمبالانس', 'سویپ'),
     ((6, 22, 24), (16, 20, 12), (45, 212, 191), GOLD)),
    ('chart', 'تحلیل نمودار', ('نمودار', 'چارت', 'تحلیل تکنیکال', 'کندل', 'روند', 'حمایت', 'مقاومت'),
     ((10, 9, 5), (26, 19, 8), (46, 204, 140), GOLD)),
    ('basics', 'مبانی فارکس', ('فارکس', 'مبتدی', 'آموزش', 'بازار', 'معامله'),
     ((8, 22, 22), (20, 16, 8), GOLD, (46, 204, 140))),
]

DEFAULT_TOPIC = ('chart', 'تحلیل بازار فارکس',
                 ((10, 9, 5), (26, 19, 8), (46, 204, 140), GOLD))


def detect_topic(*texts):
    """Return (scene_key, badge_text, palette) for the given texts."""
    haystack = ' '.join(str(t or '') for t in texts).lower()
    # 'basics' is the broadest topic (فارکس/بازار/معامله appear almost
    # everywhere), so a specific topic must win ties against it: require a
    # strictly higher score to replace a specific best, but let basics
    # only win when nothing specific matched.
    best, best_hits = None, 0
    for scene, badge, keywords, palette in TOPICS:
        hits = sum(1 for kw in keywords if kw.lower() in haystack)
        if hits > best_hits and (scene != 'basics' or best is None):
            best, best_hits = (scene, badge, palette), hits
    if best is None:
        return DEFAULT_TOPIC[0], DEFAULT_TOPIC[1], DEFAULT_TOPIC[2]
    return best


# --------------------------------------------------------------------------
# Drawing helpers
# --------------------------------------------------------------------------

def _gradient(img, top, bottom):
    from PIL import ImageDraw
    w, h = img.size
    draw = ImageDraw.Draw(img)
    for y in range(h):
        ratio = y / max(h - 1, 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * ratio) for i in range(3))
        draw.line([(0, y), (w, y)], fill=color)
    return img


def _glow(img, cx, cy, radius, color, strength=0.5):
    from PIL import Image, ImageDraw, ImageFilter
    w, h = img.size
    glow = Image.new('RGB', (w, h), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=color)
    glow = glow.filter(ImageFilter.GaussianBlur(radius // 2))
    return Image.blend(img, Image.composite(glow, img, glow.convert('L')), strength)


def _grid(draw, w, h, step, alpha=13):
    for x in range(0, w, step):
        draw.line([(x, 0), (x, h)], fill=(255, 255, 255, alpha), width=1)
    for y in range(0, h, step):
        draw.line([(0, y), (w, y)], fill=(255, 255, 255, alpha), width=1)


def _vignette(img, strength=90):
    # Darken edges so the full-frame background photo/scene feels cinematic
    # and the headline panel stays readable.
    from PIL import Image, ImageDraw, ImageFilter
    w, h = img.size
    mask = Image.new('L', (w, h), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([-w * 0.25, -h * 0.35, w * 1.25, h * 1.35], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(min(w, h) // 4))
    dark = Image.new('RGB', (w, h), (0, 0, 0))
    return Image.composite(img, Image.blend(img, dark, strength / 255.0), mask)


def _shade(color, factor):
    # Scale an RGB color by factor (0..1.6) for fake 3D face shading.
    return tuple(max(0, min(255, int(c * factor))) for c in color[:3])


def _floor_reflection(img, floor_y, height=110, strength=0.55):
    # Mirror the strip above floor_y below it, faded and blurred.
    # This is the cheap Pillow trick behind a believable reflective floor:
    # take the scene slice just above the floor line, flip it vertically,
    # compress it, fade it toward black with a vertical gradient mask and
    # blur it slightly. The result reads as a glossy dark floor reflection
    # instead of a drawn line. Returns a new RGB image.
    from PIL import Image, ImageFilter
    w, h = img.size
    floor_y = max(10, min(h - 12, int(floor_y)))
    height = max(8, min(int(height), h - floor_y))
    strip_h = min(height, floor_y)
    strip = img.crop((0, floor_y - strip_h, w, floor_y)).transpose(
        Image.Transpose.FLIP_TOP_BOTTOM)
    if strip.size[1] != height:
        strip = strip.resize((w, height), Image.Resampling.LANCZOS)
    # Fade: strongest right below the floor line, gone at the bottom.
    mask = Image.new('L', (w, height), 0)
    md = ImageDraw.Draw(mask)
    for yy in range(height):
        alpha = int(255 * strength * (1.0 - yy / float(height)) ** 1.6)
        md.line([(0, yy), (w, yy)], fill=alpha)
    mask = mask.filter(ImageFilter.GaussianBlur(2))
    out = img.copy()
    base = out.crop((0, floor_y, w, floor_y + height))
    blended = Image.composite(strip, base, mask)
    blended = blended.filter(ImageFilter.GaussianBlur(1.2))
    out.paste(blended, (0, floor_y))
    return out


def _bar_3d(draw, cx, top, bottom, half_w, color, depth=None, light=(255, 244, 200)):
    # Draw one bar with fake 3D depth: dark side face, bright top face,
    # a soft front gradient and a specular highlight strip. This is what
    # makes flat Pillow bars read as glowing 3D columns in the sample.
    depth = depth or max(6, int(half_w * 0.55))
    dark = _shade(color, 0.42)
    mid = _shade(color, 0.78)
    # Side face (right, darker) — drawn first so the front overlaps it.
    draw.polygon([(cx + half_w, top), (cx + half_w + depth, top - depth),
                  (cx + half_w + depth, bottom - depth), (cx + half_w, bottom)],
                 fill=dark)
    # Top face (brightest, catches the light).
    draw.polygon([(cx - half_w, top), (cx - half_w + depth, top - depth),
                  (cx + half_w + depth, top - depth), (cx + half_w, top)],
                 fill=_shade(color, 1.25))
    # Front face with a simple vertical gradient (bright top -> mid).
    span = max(1, int(bottom - top))
    for i in range(0, span, 6):
        ratio = i / float(span)
        c = tuple(int(color[j] + (mid[j] - color[j]) * ratio) for j in range(3))
        draw.rectangle([cx - half_w, top + i, cx + half_w, min(bottom, top + i + 6)],
                       fill=c)
    # Specular highlight: thin bright strip near the left edge.
    draw.rectangle([cx - half_w + 2, top + 4, cx - half_w + 6, bottom - 4],
                   fill=light + (120,))


def _bg_scene(draw, scene, box, accent, accent2):
    """Full-frame background illustration for a topic (drawn LARGE behind
    the headline panel). Same scene functions, scaled to the whole canvas
    area so the cover background itself is a related picture, not a flat
    gradient. Decorative education art only; no fake readable data."""
    fn = SCENES.get(scene, _scene_chart)
    try:
        fn(draw, box, accent, accent2)
    except Exception:
        _scene_chart(draw, box, accent, accent2)


def _bg_texture(draw, w, h, scene, accent, accent2):
    """Topic-specific background texture layer over the gradient:
    faint oversized candles / rings / arcs echoing the topic scene."""
    rng = random.Random(hash(scene) & 0xFFFF)
    if scene in ('chart', 'lit', 'basics'):
        # Oversized faint candles across the lower background.
        if scene == 'lit':
            # Faint liquidity / order-block bands framing the background.
            draw.rectangle([0, int(h * 0.10), w, int(h * 0.20)], fill=accent + (46,))
            draw.rectangle([0, int(h * 0.80), w, int(h * 0.90)], fill=(235, 96, 96, 46))
        count = 14
        step = w / count
        base = h * 0.72
        price = base
        for i in range(count):
            cx = step * i + step / 2
            drift = rng.uniform(-1, 1.2)
            price -= drift * h * 0.045
            price = max(h * 0.3, min(h * 0.92, price))
            bh = rng.uniform(h * 0.05, h * 0.13)
            col = accent if drift >= 0 else (235, 96, 96)
            draw.line([(cx, price - bh / 2 - 14), (cx, price + bh / 2 + 14)],
                      fill=col + (70,), width=5)
            draw.rectangle([cx - step * 0.24, price - bh / 2, cx + step * 0.24,
                            price + bh / 2], fill=col + (80,))
    elif scene == 'session':
        cx, cy = int(w * 0.5), int(h * 0.55)
        for r in (int(h * 0.42), int(h * 0.34), int(h * 0.26)):
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=accent + (90,), width=3)
        for i in range(12):
            a = math.radians(i * 30)
            draw.line([(cx + int(h * 0.36 * math.sin(a)), cy - int(h * 0.36 * math.cos(a))),
                       (cx + int(h * 0.42 * math.sin(a)), cy - int(h * 0.42 * math.cos(a)))],
                      fill=accent2 + (110,), width=4)
    elif scene in ('risk', 'psychology'):
        cx, cy = int(w * 0.5), int(h * 0.5)
        for r in (int(h * 0.5), int(h * 0.4), int(h * 0.3)):
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=accent + (55,), width=3)
        draw.ellipse([cx - 14, cy - 14, cx + 14, cy + 14], fill=accent2 + (90,))
    elif scene == 'scenario':
        my = h // 2
        draw.line([(0, my), (w // 2, my)], fill=accent2 + (100,), width=6)
        draw.line([(w // 2, my), (w - 40, int(h * 0.18))], fill=accent + (110,), width=6)
        draw.line([(w // 2, my), (w - 40, int(h * 0.82))], fill=(235, 96, 96, 110), width=6)
    elif scene == 'news':
        for r_i in range(3):
            for c_i in range(7):
                cw, ch = w // 7, (h - 120) // 3
                x0, y0 = c_i * cw + 10, 60 + r_i * ch + 8
                fill = accent + (60,) if (c_i + r_i) % 5 == 0 else (255, 255, 255, 26)
                draw.rounded_rectangle([x0, y0, x0 + cw - 20, y0 + ch - 16],
                                       radius=12, fill=fill)
    else:  # journal / default
        for i in range(6):
            ly = int(h * (0.18 + i * 0.12))
            draw.line([(50, ly), (w - 50, ly)], fill=(255, 255, 255, 36), width=3)
            draw.line([(w - 110, ly - 8), (w - 92, ly + 8), (w - 64, ly - 14)],
                      fill=accent + (120,), width=5)


def _headline_panel(img, box, radius=28):
    """Translucent dark panel (with gold rim) behind the RTL headline so
    text stays perfectly readable over the full-frame background scene."""
    from PIL import Image, ImageDraw, ImageFilter
    w, h = img.size
    overlay = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle(box, radius=radius, fill=(3, 14, 11, 185),
                         outline=GOLD + (255,), width=3)
    img_rgba = img.convert('RGBA')
    img_rgba.alpha_composite(overlay)
    return img_rgba.convert('RGB')


def _shadow_card(img, box, radius, fill, shadow_offset=10):
    """Rounded card with soft shadow, pasted back onto img. Returns draw."""
    from PIL import Image, ImageDraw, ImageFilter
    x0, y0, x1, y1 = box
    shadow = Image.new('RGBA', img.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([x0, y0 + shadow_offset, x1, y1 + shadow_offset],
                         radius=radius, fill=(0, 0, 0, 130))
    shadow = shadow.filter(ImageFilter.GaussianBlur(12))
    img.paste(Image.alpha_composite(img.convert('RGBA'), shadow).convert('RGB'),
              (0, 0))
    draw = ImageDraw.Draw(img, 'RGBA')
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=GOLD, width=3)
    return draw


def _wrap(draw, text, font, max_width, max_lines=3):
    # Words that must never end a line (dangling conjunctions/prepositions).
    _DANGLE = {'و', 'یا', 'در', 'به', 'از', 'با', 'که', 'را', 'تا', 'هم', 'بر'}
    words = _clean(text).split()
    def _wlen(s):
        try:
            return draw.textlength(s, font=font)
        except Exception:
            return len(s) * 20
    # Greedy first pass, then REBALANCE: repeatedly move the last word of
    # the longest early line to the start of the next line while that keeps
    # every line within max_width and no line ends with a dangling word.
    # This fixes both 'و' at a line end and orphans like 'و طمع' on the
    # last line ('روان‌شناسی معامله‌گر؛ کنترل ترس و طمع' -> 2 even lines).
    lines, current = [], ''
    for word in words:
        trial = (current + ' ' + word).strip()
        if current and _wlen(trial) > max_width:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    def _fits(s):
        return _wlen(s) <= max_width
    def _bad_end(s):
        w = s.split()
        return bool(w) and w[-1] in _DANGLE
    # Case C (balance): if the first line is much longer than the second,
    # move its last word down — but never onto a line that would then end
    # dangling, and never if the first line itself ends dangling (Case A
    # handles that). This turns 'آموزش نقدینگی و / سویپ نقدینگی در بازار'
    # into balanced lines instead of an orphaned 'و' at the end.
    def _balance_once():
        for i in range(len(lines) - 1):
            cw = lines[i].split()
            nw = lines[i + 1].split()
            if len(cw) < 3 or len(nw) < 2 or _bad_end(lines[i]):
                continue
            if _wlen(lines[i]) < _wlen(lines[i + 1]) * 1.35:
                continue
            cand_cur = ' '.join(cw[:-1])
            cand_nxt = cw[-1] + ' ' + lines[i + 1]
            if _fits(cand_cur) and _fits(cand_nxt) and not _bad_end(cand_cur):
                lines[i] = cand_cur
                lines[i + 1] = cand_nxt
                return True
        return False
    while _balance_once():
        pass
    for _ in range(6):
        changed = False
        for i in range(len(lines) - 1):
            cur_words = lines[i].split()
            nxt_words = lines[i + 1].split()
            if len(cur_words) < 2:
                continue
            # Case A: current line ENDS with a dangling word ('… در' /
            # '… و'): move that word down to start the next line.
            if _bad_end(lines[i]) and len(cur_words) >= 2:
                cand_cur = ' '.join(cur_words[:-1])
                cand_nxt = cur_words[-1] + ' ' + lines[i + 1]
                if _fits(cand_cur) and _fits(cand_nxt) and not _bad_end(cand_cur):
                    lines[i] = cand_cur
                    lines[i + 1] = cand_nxt
                    changed = True
                    continue
            # Case B: next line is an orphan ('و طمع' / single word):
            # pull one word down from the current line.
            if len(cur_words) >= 3 and len(nxt_words) >= 1:
                orphan = len(nxt_words) <= 2 or (
                    nxt_words[0] in _DANGLE and len(nxt_words) <= 3)
                if orphan:
                    cand_cur = ' '.join(cur_words[:-1])
                    cand_nxt = cur_words[-1] + ' ' + lines[i + 1]
                    if _fits(cand_cur) and _fits(cand_nxt) and not _bad_end(cand_cur):
                        lines[i] = cand_cur
                        lines[i + 1] = cand_nxt
                        changed = True
        if not changed:
            break
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(' .،؛:؟!') + '...'
        while lines[-1] and ' ' in lines[-1]:
            width = _wlen(lines[-1])
            if width <= max_width:
                break
            lines[-1] = lines[-1].rsplit(' ', 1)[0].rstrip(' .،؛:؟!') + '...'
    return lines


def _draw_shadow_text(draw, xy, text, font, fill, anchor='ra', shadow=(0, 0, 0), offset=4):
    """Bold RTL text with a dark offset shadow so it pops on any scene."""
    x, y = xy
    try:
        draw.text((x + offset, y + offset), text, font=font, fill=shadow,
                  anchor=anchor, direction='rtl', language='fa')
        draw.text(xy, text, font=font, fill=fill, anchor=anchor,
                  direction='rtl', language='fa')
    except Exception:
        draw.text((x + offset, y + offset), text, font=font, fill=shadow, anchor=anchor)
        draw.text(xy, text, font=font, fill=fill, anchor=anchor)


def _chip(draw, x_right, y, text, font, fg=INK, bg=GOLD):
    """Highlighted rounded chip (RTL, right-aligned at x_right)."""
    text = _clean(text)
    try:
        tw = draw.textlength(text, font=font)
    except Exception:
        tw = len(text) * 16
    th = font.size + 22 if hasattr(font, 'size') else 40
    x0 = int(x_right - tw - 36)
    draw.rounded_rectangle([x0, y, x_right, y + th], radius=th // 2, fill=bg)
    _draw_shadow_text(draw, (x_right - 18, y + th // 2), text, font, fg,
                      anchor='rm', shadow=None, offset=0)
    return y + th


# --------------------------------------------------------------------------
# Scene illustrations (decorative education art; no fake market data claim)
# --------------------------------------------------------------------------

def _scene_risk(draw, box, accent, accent2):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    wdt = min(x1 - x0, y1 - y0)
    # Rounded-top shield with a check mark: protection + correct risk.
    half = wdt // 2 - 14
    top_y = cy - half
    bot_y = cy + half
    shield = [(cx - half, top_y + half // 3), (cx - half, cy),
              (cx, bot_y), (cx + half, cy), (cx + half, top_y + half // 3)]
    draw.polygon(shield, fill=(240, 252, 246), outline=accent, width=7)
    # Soft right-side shading so the flat shield gains a little depth.
    draw.polygon([(cx, top_y + half // 3), (cx, bot_y), (cx + half, cy),
                  (cx + half, top_y + half // 3)], fill=(0, 0, 0, 16))
    # Inner gold rim
    rim = half - 18
    inner = [(cx - rim, top_y + half // 3 + 16), (cx - rim, cy - 4),
             (cx, bot_y - 22), (cx + rim, cy - 4), (cx + rim, top_y + half // 3 + 16)]
    draw.line(inner + [inner[0]], fill=accent2, width=4)
    # Bold check mark
    lw = max(10, half // 12)
    draw.line([(cx - half // 2, cy - 4), (cx - half // 6, cy + half // 3),
               (cx + half // 2, cy - half // 2)], fill=(22, 140, 90), width=lw)
    # Dashed stop-loss line with a prohibition marker under the shield
    # (a plain arrow here read as a buy/sell direction cue).
    ly = min(y1 - 12, bot_y + 26)
    for x in range(x0 + 10, x1 - 42, 26):
        draw.line([(x, ly), (x + 14, ly)], fill=(235, 96, 96), width=6)
    px = x1 - 24
    draw.ellipse([px - 13, ly - 13, px + 13, ly + 13], outline=(235, 96, 96), width=5)
    draw.line([(px - 9, ly + 9), (px + 9, ly - 9)], fill=(235, 96, 96), width=5)


def _scene_journal(draw, box, accent, accent2):
    x0, y0, x1, y1 = box
    # Notebook page
    draw.rounded_rectangle(box, radius=14, fill=(250, 247, 238), outline=accent, width=5)
    # Binding holes
    for i in range(4):
        hy = y0 + 28 + i * ((y1 - y0 - 56) // 3)
        draw.ellipse([x0 + 14, hy - 9, x0 + 32, hy + 9], fill=(210, 205, 190),
                     outline=accent2, width=2)
    # Ruled lines + checkmarks
    for i in range(5):
        ly = y0 + 52 + i * ((y1 - y0 - 80) // 4)
        draw.line([(x0 + 52, ly), (x1 - 30, ly)], fill=(170, 180, 175), width=3)
        draw.line([(x1 - 52, ly - 4), (x1 - 40, ly + 8), (x1 - 22, ly - 10)],
                  fill=(46, 160, 110), width=5)
    # Pencil resting diagonally on the page (body + wooden tip + lead)
    px, py = x1 - 34, y0 + 30
    tx, ty = px - 92, py + 132
    draw.line([(px, py), (tx, ty)], fill=accent2, width=15)
    draw.polygon([(tx, ty), (tx - 16, ty + 26), (tx + 22, ty + 16)],
                 fill=(240, 220, 180), outline=(150, 120, 80))
    draw.polygon([(tx - 5, ty + 10), (tx - 16, ty + 26), (tx + 4, ty + 20)],
                 fill=(60, 60, 66))
    draw.line([(px - 10, py + 6), (px + 8, py - 8)], fill=(200, 170, 120), width=15)


def _scene_session(draw, box, accent, accent2):
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    r = min(x1 - x0, y1 - y0) // 2 - 6
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(240, 248, 255, 240),
                 outline=accent, width=6)
    # Inner decorative ring (replaces the old stray bottom arc).
    r_in = max(20, r - 46)
    draw.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in],
                 outline=accent + (130,), width=3)
    # Hour ticks
    for i in range(12):
        a = math.radians(i * 30)
        tx1 = cx + int((r - 18) * math.sin(a)); ty1 = cy - int((r - 18) * math.cos(a))
        tx2 = cx + int((r - 34) * math.sin(a)); ty2 = cy - int((r - 34) * math.cos(a))
        draw.line([(tx1, ty1), (tx2, ty2)], fill=INK, width=4)
    # Hands at ~10:10 (session open feel)
    def hand(angle_deg, length, width, color):
        a = math.radians(angle_deg)
        draw.line([(cx, cy), (cx + int(length * math.sin(a)), cy - int(length * math.cos(a)))],
                  fill=color, width=width)
    hand(305, r - 52, 9, INK)      # hour ~10
    hand(60, r - 34, 6, accent2)   # minute ~10
    hand(180, r - 60, 4, (235, 96, 96))
    draw.ellipse([cx - 10, cy - 10, cx + 10, cy + 10], fill=GOLD, outline=INK, width=3)


def _scene_news(draw, box, accent, accent2):
    x0, y0, x1, y1 = box
    # Calendar card
    draw.rounded_rectangle(box, radius=16, fill=(250, 247, 240), outline=accent, width=5)
    head_h = (y1 - y0) // 4
    draw.rounded_rectangle([x0, y0, x1, y0 + head_h], radius=16, fill=accent)
    draw.rectangle([x0, y0 + head_h - 16, x1, y0 + head_h], fill=accent)
    for rx in (x0 + 36, x1 - 36):
        draw.rounded_rectangle([rx - 7, y0 - 16, rx + 7, y0 + 26], radius=6, fill=accent2)
    # Grid cells with two highlighted event days
    cols, rows = 7, 3
    cw = (x1 - x0 - 36) // cols
    ch = (y1 - y0 - head_h - 36) // rows
    marked = {(1, 0), (4, 1)}
    for r_i in range(rows):
        for c_i in range(cols):
            cx0 = x0 + 18 + c_i * cw
            cy0 = y0 + head_h + 18 + r_i * ch
            fill = accent2 if (c_i, r_i) in marked else (232, 236, 232)
            draw.rounded_rectangle([cx0 + 3, cy0 + 3, cx0 + cw - 3, cy0 + ch - 3],
                                   radius=8, fill=fill)
    # Bell
    bx, by = x1 - 34, y0 + head_h // 2
    draw.ellipse([bx - 16, by - 14, bx + 16, by + 16], fill=WHITE)
    draw.rectangle([bx - 4, by + 14, bx + 4, by + 22], fill=WHITE)


def _scene_scenario(draw, box, accent, accent2):
    x0, y0, x1, y1 = box
    mid_x = (x0 + x1) // 2
    mid_y = (y0 + y1) // 2
    # Fork: one path up-right, one down-right from a common origin (left)
    origin = (x0 + 26, mid_y)
    up_end = (x1 - 30, y0 + 30)
    down_end = (x1 - 30, y1 - 30)
    draw.line([origin, (mid_x, mid_y), up_end], fill=(46, 204, 140), width=9)
    draw.line([origin, (mid_x, mid_y), down_end], fill=(235, 96, 96), width=9)
    for end, color in ((up_end, (46, 204, 140)), (down_end, (235, 96, 96))):
        draw.ellipse([end[0] - 17, end[1] - 17, end[0] + 17, end[1] + 17],
                     fill=WHITE, outline=color, width=6)
    draw.ellipse([origin[0] - 15, origin[1] - 15, origin[0] + 15, origin[1] + 15],
                 fill=accent2, outline=WHITE, width=4)
    # Dashed alternative level
    for x in range(x0 + 16, x1 - 16, 26):
        draw.line([(x, y0 + 8), (x + 14, y0 + 8)], fill=accent, width=4)


def _scene_psychology(draw, box, accent, accent2):
    x0, y0, x1, y1 = box
    # Cinematic golden rising chart (admin sample language): a calm,
    # disciplined staircase of glowing bars climbing toward a bright
    # ring of light over a reflective floor. No person/head icon: the
    # previous flat head silhouette read as a clip-art icon, not a poster.
    W = x1 - x0
    H = y1 - y0
    def P(fx, fy):
        return (x0 + int(W * fx), y0 + int(H * fy))
    # Soft golden halo rings behind the chart (calm focus / discipline).
    cx, cy = P(0.58, 0.42)
    for frac, alpha in ((0.46, 34), (0.36, 52), (0.27, 78)):
        r = int(min(W, H) * frac)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r],
                     outline=accent2 + (alpha,), width=max(3, r // 40))
    # Reflective floor line near the bottom of the card.
    floor_y = P(0.5, 0.84)[1]
    draw.line([(x0 + 14, floor_y), (x1 - 14, floor_y)], fill=accent2 + (130,), width=3)
    # Rising staircase bars: mostly golden, a couple of calm red dips so
    # the chart still reads as a market (not a guaranteed profit arrow).
    bars = [(0.10, 0.34, True), (0.22, 0.46, True), (0.34, 0.40, False),
            (0.46, 0.56, True), (0.58, 0.66, True), (0.70, 0.60, False),
            (0.82, 0.78, True)]
    tops = []
    for fx, fh, up in bars:
        bx, _by = P(fx, 0.5)
        bw = max(14, int(W * 0.055))
        top = int(floor_y - H * fh)
        col = accent2 if up else (220, 90, 90)
        # Fake-3D column: dark side face, bright top face, front gradient
        # and a specular strip, so the staircase reads as glowing 3D bars
        # over the dark floor instead of flat rectangles.
        _bar_3d(draw, bx, top, floor_y, bw, col)
        draw.line([(bx, top - 10), (bx, top)], fill=col, width=4)
        tops.append((bx, top - 12))
    # Glowing golden path through the bar tops with an upward head.
    draw.line(tops, fill=accent2 + (70,), width=12)
    draw.line(tops, fill=accent2, width=5)
    ax, ay = tops[-1]
    draw.polygon([(ax + 24, ay - 2), (ax - 4, ay - 14), (ax - 2, ay + 12)], fill=accent2)


def _scene_lit(draw, box, accent, accent2):
    x0, y0, x1, y1 = box
    # Liquidity sweep: price rises, sweeps above the highs (liquidity grab),
    # then reverses down. Zones mark the liquidity pool above and the
    # order block below; a candle path makes the sweep readable.
    mid_y = (y0 + y1) // 2
    # Liquidity pool zone (top, teal)
    draw.rounded_rectangle([x0 + 10, y0 + 12, x1 - 10, y0 + 58], radius=12,
                           fill=accent, outline=WHITE, width=3)
    # Order block zone (bottom, red)
    draw.rounded_rectangle([x0 + 10, y1 - 64, x1 - 10, y1 - 14], radius=12,
                           fill=(235, 96, 96), outline=WHITE, width=3)
    # Persian zone labels on the RIGHT (the top-left of the card is under
    # the logo; the sweep spike sits centre-right, so the top label is
    # drawn after the path, left of the spike marker).
    label_font = _font(max(18, (y1 - y0) // 15), kufi=False)
    _draw_shadow_text(draw, (x1 - 24, y1 - 39), 'اردربلاک', label_font,
                      WHITE, anchor='rm', shadow=None, offset=0)
    # Candle path: up -> sweep spike into the pool -> sharp reversal down
    path = [(0.08, 0.78), (0.22, 0.66), (0.36, 0.55), (0.50, 0.44),
            (0.62, 0.30), (0.70, 0.16), (0.78, 0.34), (0.90, 0.58)]
    pts = [(x0 + int((x1 - x0) * fx), y0 + int((y1 - y0) * fy)) for fx, fy in path]
    draw.line(pts, fill=WHITE, width=6)
    for (px, py) in pts:
        draw.ellipse([px - 9, py - 9, px + 9, py + 9], fill=GOLD, outline=WHITE, width=3)
    # Sweep marker at the top of the spike
    sx, sy = pts[5]
    draw.polygon([(sx, sy - 26), (sx - 14, sy - 4), (sx + 14, sy - 4)], fill=GOLD)
    # Nudge the top zone label left of the spike marker so they never meet.
    _draw_shadow_text(draw, (sx - 26, y0 + 35), 'نقدینگی', label_font,
                      (6, 40, 36), anchor='rm', shadow=None, offset=0)
    # Imbalance gap dashes between zones
    for gx in range(x0 + 24, x1 - 24, 30):
        draw.line([(gx, mid_y), (gx + 16, mid_y)], fill=accent2, width=5)


def _scene_chart(draw, box, accent, accent2, seed=7):
    x0, y0, x1, y1 = box
    rng = random.Random(seed)
    span = x1 - x0
    count = 9
    step = span / count
    base = y0 + (y1 - y0) * 0.6
    price = base
    pts_top = []
    # Faint support/resistance bands behind the bars (chart-analysis cue).
    draw.rectangle([x0 + 6, int(y0 + (y1 - y0) * 0.30), x1 - 6,
                    int(y0 + (y1 - y0) * 0.30) + 14], fill=accent + (52,))
    draw.rectangle([x0 + 6, int(y0 + (y1 - y0) * 0.76), x1 - 6,
                    int(y0 + (y1 - y0) * 0.76) + 14], fill=(235, 96, 96, 52))
    for i in range(count):
        cx = x0 + step * i + step / 2
        drift = rng.uniform(-1, 1.2)
        price -= drift * (y1 - y0) * 0.09
        price = max(y0 + 18, min(y1 - 18, price))
        body_h = rng.uniform(22, 58)
        up = drift >= 0
        color = (46, 204, 140) if up else (235, 96, 96)
        top, bottom = price - body_h / 2, price + body_h / 2
        draw.line([(cx, top - 12), (cx, bottom + 12)], fill=color, width=4)
        # Fake-3D columns (side/top faces + front gradient + specular
        # strip) so the chart reads as glowing 3D bars like the sample,
        # instead of flat rectangles with a hard drop shadow.
        _bar_3d(draw, cx, top, bottom, step * 0.26, color)
        pts_top.append((cx, top - 16))
    # Glowing golden path over the bars (the sample's rising arrow):
    # wide soft halo first, then the bright core line and arrow head.
    draw.line(pts_top, fill=accent2 + (70,), width=13)
    draw.line(pts_top, fill=accent2, width=5)
    ax, ay = pts_top[-1]
    draw.polygon([(ax + 26, ay - 3), (ax - 4, ay - 15), (ax - 2, ay + 11)], fill=accent2)
    # Reflection floor line under the chart baseline (the real mirrored
    # reflection is composited on the full frame in the renderer).
    floor_y = min(y1 - 10, int(y0 + (y1 - y0) * 0.84))
    draw.line([(x0 + 8, floor_y), (x1 - 8, floor_y)], fill=accent2 + (110,), width=3)


def _scene_basics(draw, box, accent, accent2):
    x0, y0, x1, y1 = box
    # Three stacked learning blocks with rising steps
    steps = 3
    bw = (x1 - x0 - 20) // steps
    bh = (y1 - y0 - 20) // steps
    colors = [accent2, (46, 204, 140), accent]
    for i in range(steps):
        bx0 = x0 + 10 + i * bw
        by1 = y1 - 10 - i * bh // 2
        by0 = by1 - bh
        draw.rounded_rectangle([bx0, by0, bx0 + bw - 12, by1], radius=12,
                               fill=colors[i], outline=WHITE, width=3)
    # Graduation spark: star above the top step
    sx, sy = x1 - 44, y0 + 34
    star = []
    for i in range(10):
        ang = math.radians(-90 + i * 36)
        rad = 26 if i % 2 == 0 else 11
        star.append((sx + int(rad * math.cos(ang)), sy + int(rad * math.sin(ang))))
    draw.polygon(star, fill=GOLD, outline=WHITE)


SCENES = {
    'risk': _scene_risk,
    'journal': _scene_journal,
    'session': _scene_session,
    'news': _scene_news,
    'scenario': _scene_scenario,
    'psychology': _scene_psychology,
    'lit': _scene_lit,
    'chart': _scene_chart,
    'basics': _scene_basics,
}


# --------------------------------------------------------------------------
# Main renderer
# --------------------------------------------------------------------------

def render_illustrated_cover(title, subtitle='', hook='', width=1200, height=630):
    """Render a topic-illustrated cover with a related background picture.

    Layout v3 (review of v2 samples): the background is a related picture —
    topic texture across the frame plus ONE large, soft, blurred echo of the
    topic motif confined behind the focal card (never behind the headline,
    where a duplicate read as clutter). The headline block is vertically
    centred inside its panel, and subtitle + hook can both appear.
    Returns JPEG bytes (1200x630 default).
    """
    from PIL import Image, ImageDraw
    scene, badge, palette = detect_topic(title, subtitle, hook)
    top, bottom, accent, accent2 = palette
    img = Image.new('RGB', (width, height), top)
    img = _gradient(img, top, bottom)
    # Cinematic floor: warm horizon glow low in the frame plus a faint
    # reflective floor line, echoing the admin's black-gold sample. The
    # headline panel is drawn later with its own dark fill, so text
    # readability is unaffected.
    img = _glow(img, int(width * 0.30), int(height * 0.82),
                int(min(width, height) * 0.46), (96, 72, 24), 0.34)
    _floor = ImageDraw.Draw(img, 'RGBA')
    _fy = int(height * 0.86)
    _floor.line([(0, _fy), (width, _fy)], fill=GOLD + (90,), width=2)
    for _fx in range(0, width, max(60, width // 14)):
        _floor.line([(_fx, _fy + 8), (_fx + max(24, width // 60), _fy + 8)],
                    fill=GOLD + (45,), width=2)
    img = _glow(img, int(width * 0.78), int(height * 0.18), int(min(width, height) * 0.42),
                (90, 70, 20), 0.45)
    # Layout geometry is needed early: the background motif must sit behind
    # the focal card only, and the headline side stays calm and dark.
    vertical = height > width
    square = (not vertical) and abs(width - height) <= max(8, width // 20)
    margin = 56
    if vertical:
        art_box = [margin, int(height * 0.06), width - margin,
                   int(height * 0.06) + int(height * 0.38)]
        # Panel bottom leaves room for the candle strip BELOW it (no
        # overlap): strip occupies roughly 0.815H..0.945H.
        panel_box = [margin - 18, int(height * 0.475), width - margin + 18,
                     int(height * 0.815)]
        title_size, hook_size = 52, 31
        usable = width - 2 * margin
        text_right = width - margin
    elif square:
        art_box = [margin, int(height * 0.16), margin + int(width * 0.42),
                   int(height * 0.84)]
        panel_box = [int(width * 0.47), int(height * 0.14),
                     width - margin + 18, int(height * 0.86)]
        title_size, hook_size = 52, 31
        usable = panel_box[2] - panel_box[0] - 56
        text_right = panel_box[2] - 28
    else:
        art_w = int(width * 0.34)
        art_box = [margin, int(height * 0.16), margin + art_w, int(height * 0.80)]
        panel_box = [int(width * 0.40), int(height * 0.10),
                     width - margin + 18, int(height * 0.86)]
        title_size, hook_size = 58, 34
        usable = panel_box[2] - panel_box[0] - 56
        text_right = panel_box[2] - 28
    # --- Related background PICTURE (v3) ---
    # 1) Topic texture drawn faintly across the whole frame on the base image.
    _tex = ImageDraw.Draw(img, 'RGBA')
    _bg_texture(_tex, width, height, scene, accent, accent2)
    # 2) ONE large soft echo of the topic motif, blurred hard and confined
    #    to a padded box behind the focal card (spatial mask => no smear
    #    behind the headline panel).
    from PIL import ImageFilter as _IF
    _mx0 = max(0, art_box[0] - int(width * 0.07))
    _my0 = max(0, art_box[1] - int(height * 0.07))
    _mx1 = min(width, art_box[2] + int(width * 0.07))
    _my1 = min(height, art_box[3] + int(height * 0.07))
    _echo = Image.new('RGB', (_mx1 - _mx0, _my1 - _my0), top)
    _echo = _gradient(_echo, top, bottom)
    _ed = ImageDraw.Draw(_echo, 'RGBA')
    _bg_scene(_ed, scene, [4, 4, _echo.size[0] - 4, _echo.size[1] - 4], accent, accent2)
    _echo = _echo.filter(_IF.GaussianBlur(max(14, min(_echo.size) // 14)))
    _mask = Image.new('L', _echo.size, 0)
    _md = ImageDraw.Draw(_mask)
    _md.rounded_rectangle([0, 0, _echo.size[0] - 1, _echo.size[1] - 1],
                          radius=60, fill=255)
    _mask = _mask.filter(_IF.GaussianBlur(45))
    _base_crop = img.crop((_mx0, _my0, _mx1, _my1))
    img.paste(Image.composite(_echo, _base_crop, _mask), (_mx0, _my0))
    img = _vignette(img, strength=80)
    draw = ImageDraw.Draw(img, 'RGBA')
    _grid(draw, width, height, 90)
    draw.rectangle([14, 14, width - 15, height - 15], outline=GOLD, width=3)

    # Translucent headline panel over the background picture (readability).
    img = _headline_panel(img, panel_box)
    draw = ImageDraw.Draw(img, 'RGBA')

    # Illustration card with shadow
    card_fill = (255, 255, 255, 26)
    _shadow_card(img, art_box, 26, card_fill)
    draw = ImageDraw.Draw(img, 'RGBA')
    inset = 26
    inner = [art_box[0] + inset, art_box[1] + inset, art_box[2] - inset, art_box[3] - inset]
    scene_fn = SCENES.get(scene, _scene_chart)
    try:
        if scene == 'chart':
            scene_fn(draw, inner, accent, accent2)
        else:
            scene_fn(draw, inner, accent, accent2)
    except Exception:
        _scene_chart(draw, inner, accent, accent2)

    # Real reflective floor: mirror the strip just above the card's floor
    # line below it, faded + blurred, so the golden subject appears to sit
    # on a glossy dark floor like the admin sample. Applied only inside
    # the art card band so it never touches the headline panel text.
    try:
        _floor_y = inner[1] + int((inner[3] - inner[1]) * 0.84)
        _band_h = max(18, int((inner[3] - inner[1]) * 0.16))
        img = _floor_reflection(img, _floor_y, height=_band_h, strength=0.5)
        draw = ImageDraw.Draw(img, 'RGBA')
        draw.line([(inner[0] + 6, _floor_y), (inner[2] - 6, _floor_y)],
                  fill=accent2 + (150,), width=3)
    except Exception:
        pass

    # --- Headline block: measure first, then centre it vertically ---
    title_clean = _clean(title) or _clean(hook) or 'تحلیل بازار فارکس'
    hook_clean = _clean_sans(hook)
    show_hook = bool(hook_clean and hook_clean != title_clean)
    sub_clean = _clean_sans(subtitle)
    show_sub = bool(sub_clean and sub_clean != title_clean and sub_clean != hook_clean)
    badge_font = _font(max(22, title_size // 2), kufi=True)
    badge_h = badge_font.size + 22
    # Title fit: largest size whose wrap is balanced (no 1-word last line).
    lines, title_font = [], _font(title_size, kufi=True)
    for size in (title_size, title_size - 6, title_size - 12, 40, 36, 34):
        if size < 30:
            continue
        title_font = _font(size, kufi=True)
        lines = _wrap(draw, title_clean, title_font, usable, max_lines=3)
        if len(lines) <= 1 or len(lines[-1].split()) >= 2:
            break
    title_line_h = int(title_font.size * 1.28)
    # Hook fit: prefer one balanced chip line (shrink to 22pt if needed).
    hook_lines, hook_font = [], _font(hook_size, kufi=False)
    if show_hook:
        hook_font = _font(hook_size, kufi=False)
        hook_lines = _wrap(draw, hook_clean, hook_font, usable - 30, max_lines=2)
        for hsize in (hook_size - 2, hook_size - 4, 26, 24, 22):
            hook_font = _font(hsize, kufi=False)
            trial = _wrap(draw, hook_clean, hook_font, usable - 30, max_lines=2)
            if len(trial) == 1:
                hook_lines = trial
                break
            if len(trial) <= 2 and len(trial[-1].split()) >= 3:
                hook_lines = trial
        else:
            hook_font = _font(22, kufi=False)
            hook_lines = _wrap(draw, hook_clean, hook_font, usable - 30, max_lines=2)
    sub_lines, sub_font = [], _font(28, kufi=False)
    if show_sub:
        sub_font = _font(28, kufi=False)
        sub_lines = _wrap(draw, sub_clean, sub_font, usable, max_lines=2)
        for ssize in (26, 24, 22):
            if len(sub_lines) <= 1:
                break
            sub_font = _font(ssize, kufi=False)
            sub_lines = _wrap(draw, sub_clean, sub_font, usable, max_lines=2)
    hook_h = (hook_font.size + 22) if hasattr(hook_font, 'size') else 40
    total_h = badge_h + 20 + len(lines) * title_line_h
    if show_hook:
        total_h += 16 + len(hook_lines) * (hook_h + 10)
    if show_sub:
        total_h += 14 + len(sub_lines) * 38
    y = panel_box[1] + max(24, (panel_box[3] - panel_box[1] - total_h) // 2)
    # Topic badge chip above the headline
    y = _chip(draw, text_right, y, badge, badge_font)
    y += 20
    for line in lines:
        _draw_shadow_text(draw, (text_right, y), line, title_font, WHITE)
        y += title_line_h
    if show_hook:
        y += 16
        for line in hook_lines:
            y = _chip(draw, text_right, y, line, hook_font) + 10
    if show_sub:
        y += 14
        for line in sub_lines:
            _draw_shadow_text(draw, (text_right, y), line, sub_font, (190, 224, 205))
            y += 38

    # Vertical covers: a mini candle strip BELOW the headline panel (never
    # overlapping it) so the bottom of the frame is never an empty void.
    if vertical:
        # The panel was already shortened at layout time, so this strip
        # sits strictly below it with a clear gap.
        strip = [margin, panel_box[3] + 16, width - margin, height - 70]
        _shadow_card(img, strip, 22, (255, 255, 255, 18))
        draw = ImageDraw.Draw(img, 'RGBA')
        _scene_chart(draw, [strip[0] + 22, strip[1] + 16, strip[2] - 22, strip[3] - 16],
                     accent, accent2, seed=11)

    # Risk notice strip
    notice_font = _font(23, kufi=False)
    notice = 'محتوای آموزشی - توصیه معاملاتی یا تضمین سود نیست'
    draw.rectangle([0, height - 52, width, height], fill=(0, 0, 0))
    _draw_shadow_text(draw, (width / 2, height - 26), notice, notice_font,
                      GOLD, anchor='mm', shadow=None, offset=0)

    # Official circular logo in the top-left safe area ABOVE the art card
    # (skipped automatically if already present). Kept clear of the subject
    # so the illustration itself is never covered.
    try:
        import brand_logo
        _logo_frac = 0.13 if vertical else 0.12
        img = brand_logo.overlay_on_pil_image(
            img, corner='top-left' if not vertical else 'top-right',
            fraction=_logo_frac)
    except Exception:
        pass
    buf = io.BytesIO()
    img.convert('RGB').save(buf, format='JPEG', quality=90)
    return buf.getvalue()


def render_reel_cover_art(title, hook='', width=720, height=1280):
    """Vertical illustrated reel cover (same engine, vertical layout)."""
    return render_illustrated_cover(title, '', hook, width=width, height=height)
