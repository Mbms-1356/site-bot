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
    t = str(text or '')
    t = t.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹', '0123456789'))
    t = t.translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789'))
    # Quote marks render as box glyphs in the bundled fonts: drop them.
    t = t.replace('«', ' ').replace('»', ' ').replace('“', ' ').replace('”', ' ')
    t = t.replace('"', ' ')
    t = t.replace('—', '-').replace('–', '-').replace('ـ', '')
    t = t.replace('…', '...').replace('+', 'و')
    t = t.replace('(', '').replace(')', '').replace('؟', '')
    return re.sub(r'\s+', ' ', t).strip()


# --------------------------------------------------------------------------
# Topic detection: scene key, badge text, palette
# --------------------------------------------------------------------------

TOPICS = [
    # (scene, badge, keywords, palette(top, bottom, accent, accent2))
    ('risk', 'مدیریت ریسک', ('ریسک', 'حد ضرر', 'ابطال', 'حجم معامله', 'سرمایه', 'استاپ'),
     ((10, 26, 24), (6, 46, 36), (46, 204, 140), GOLD)),
    ('journal', 'ژورنال معاملاتی', ('ژورنال', 'ثبت', 'دفترچه', 'یادداشت', 'مرور'),
     ((26, 20, 8), (44, 34, 12), GOLD, (255, 213, 128))),
    ('session', 'سشن‌های بازار', ('سشن', 'لندن', 'نیویورک', 'فرانکفورت', 'توکیو', 'بازار باز', 'کلوز'),
     ((8, 22, 44), (10, 48, 74), (86, 180, 255), GOLD)),
    ('news', 'تقویم اقتصادی', ('خبر', 'تقویم', 'تورم', 'نرخ بهره', 'بانک مرکزی', 'داده'),
     ((40, 16, 28), (66, 22, 40), (255, 122, 140), GOLD)),
    ('scenario', 'سناریو و برنامه', ('سناریو', 'برنامه', 'استراتژی', 'پلن', 'جایگزین'),
     ((22, 18, 48), (38, 28, 74), (167, 139, 250), GOLD)),
    ('psychology', 'روان‌شناسی معامله‌گر', ('روان', 'احساس', 'ترس', 'طمع', 'فومو', 'صبر', 'انضباط', 'ذهن'),
     ((34, 20, 10), (64, 36, 14), (255, 171, 64), GOLD)),
    # Badge stays pure Persian: Latin letters render as boxes in the display font.
    ('lit', 'آموزش نقدینگی', ('lit', 'لیکوییدیتی', 'نقدینگی', 'اوردر بلاک', 'ایمبالانس', 'سویپ'),
     ((8, 30, 34), (10, 58, 58), (45, 212, 191), GOLD)),
    ('chart', 'تحلیل نمودار', ('نمودار', 'چارت', 'تحلیل تکنیکال', 'کندل', 'روند', 'حمایت', 'مقاومت'),
     ((7, 32, 26), (4, 26, 38), (46, 204, 140), GOLD)),
    ('basics', 'مبانی فارکس', ('فارکس', 'مبتدی', 'آموزش', 'بازار', 'معامله'),
     ((10, 30, 30), (8, 44, 52), GOLD, (46, 204, 140))),
]

DEFAULT_TOPIC = ('chart', 'تحلیل بازار فارکس',
                 ((7, 32, 26), (4, 26, 38), (46, 204, 140), GOLD))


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
    words = _clean(text).split()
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
    if len(lines) > max_lines:
        lines = lines[:max_lines]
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
    # Inner gold rim
    rim = half - 18
    inner = [(cx - rim, top_y + half // 3 + 16), (cx - rim, cy - 4),
             (cx, bot_y - 22), (cx + rim, cy - 4), (cx + rim, top_y + half // 3 + 16)]
    draw.line(inner + [inner[0]], fill=accent2, width=4)
    # Bold check mark
    lw = max(10, half // 12)
    draw.line([(cx - half // 2, cy - 4), (cx - half // 6, cy + half // 3),
               (cx + half // 2, cy - half // 2)], fill=(22, 140, 90), width=lw)
    # Stop-loss level line with flag under the shield
    ly = min(y1 - 12, bot_y + 26)
    draw.line([(x0 + 10, ly), (x1 - 34, ly)], fill=(235, 96, 96), width=6)
    draw.polygon([(x1 - 34, ly - 12), (x1 - 8, ly), (x1 - 34, ly + 12)],
                 fill=(235, 96, 96))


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
    # Sun arc under the clock (session band)
    draw.arc([x0 + 6, cy + r // 3, x1 - 6, cy + r + 26], 200, 340, fill=accent, width=6)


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
    # Head-and-shoulders silhouette (kept inside the card) with a calm
    # candle chart inside the head: composure under market noise.
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2 - 14
    r = min(x1 - x0, y1 - y0) // 2 - 26
    # Shoulders
    draw.pieslice([cx - r - 26, cy + r // 2, cx + r + 26, cy + r + 52],
                  180, 360, fill=(248, 240, 224), outline=accent, width=5)
    # Head
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(248, 240, 224),
                 outline=accent, width=6)
    # Thought bubbles rising from the head (inside the card bounds)
    for (bx, by, br) in ((cx + r - 16, cy - r - 18, 13), (cx + r + 6, cy - r - 38, 19),
                         (cx + r + 30, cy - r - 58, 26)):
        if bx + br <= x1 - 4 and by - br >= y0 + 4:
            draw.ellipse([bx - br, by - br, bx + br, by + br], fill=accent2,
                         outline=WHITE, width=3)
    # Calm wave line across the head (composure)
    pts = []
    for x in range(cx - r + 22, cx + r - 22, 8):
        pts.append((x, cy + r // 3 + int(14 * math.sin((x - cx) / 26.0))))
    draw.line(pts, fill=(46, 140, 110), width=7)
    # Two steady candles inside the head
    for off, up in ((-30, True), (22, False)):
        col = (46, 160, 110) if up else (220, 90, 90)
        bx = cx + off
        top = cy - r // 2 + (0 if up else 18)
        bot = top + 52
        draw.line([(bx, top - 14), (bx, bot + 14)], fill=col, width=5)
        draw.rectangle([bx - 13, top, bx + 13, bot], fill=col)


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
        draw.rectangle([cx - step * 0.26, top, cx + step * 0.26, bottom], fill=color)
        pts_top.append((cx, top - 16))
    # Trend arrow over candles
    draw.line(pts_top, fill=accent2, width=4)
    ax, ay = pts_top[-1]
    draw.polygon([(ax + 22, ay), (ax - 2, ay - 12), (ax - 2, ay + 12)], fill=accent2)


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
    """Render a topic-illustrated cover. Returns JPEG bytes (1200x630 default)."""
    from PIL import Image, ImageDraw
    scene, badge, palette = detect_topic(title, subtitle, hook)
    top, bottom, accent, accent2 = palette
    img = Image.new('RGB', (width, height), top)
    img = _gradient(img, top, bottom)
    img = _glow(img, int(width * 0.78), int(height * 0.18), int(min(width, height) * 0.42),
                (90, 70, 20), 0.45)
    draw = ImageDraw.Draw(img, 'RGBA')
    _grid(draw, width, height, 90)
    draw.rectangle([14, 14, width - 15, height - 15], outline=GOLD, width=3)

    vertical = height > width
    margin = 56
    if vertical:
        # Illustration card across the top, headline + hook below it.
        art_h = int(height * 0.40)
        art_box = [margin, int(height * 0.07), width - margin, int(height * 0.07) + art_h]
        text_right = width - margin
        title_size, hook_size = 50, 30
        usable = width - 2 * margin
        y = int(height * 0.50)
    else:
        # Illustration card on the left, headline block on the right (RTL).
        art_w = int(width * 0.34)
        art_box = [margin, int(height * 0.16), margin + art_w, int(height * 0.80)]
        text_right = width - margin
        title_size, hook_size = 58, 34
        usable = int(width * 0.52)
        y = int(height * 0.20)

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

    # Topic badge chip above the headline
    badge_font = _font(max(22, title_size // 2), kufi=True)
    y = _chip(draw, text_right, y, badge, badge_font)
    y += 22

    # Bold headline with shadow (Kufi display font, auto-fit down to 34).
    # A one-word final line reads as a layout bug, so keep shrinking until
    # the wrap is balanced (or accept the smallest size).
    title_clean = _clean(title) or _clean(hook) or 'تحلیل بازار فارکس'
    lines, title_font = [], _font(title_size, kufi=True)
    for size in (title_size, title_size - 6, title_size - 12, 40, 36, 34):
        if size < 30:
            continue
        title_font = _font(size, kufi=True)
        lines = _wrap(draw, title_clean, title_font, usable, max_lines=3)
        if len(lines) <= 1 or len(lines[-1].split()) >= 2:
            break
    for line in lines:
        _draw_shadow_text(draw, (text_right, y), line, title_font, WHITE)
        y += int(title_font.size * 1.28)

    # Hook chip (highlighted) when different from the title
    hook_clean = _clean(hook)
    if hook_clean and hook_clean != title_clean:
        y += 16
        # Prefer ONE balanced chip line (shrink to 22pt if needed); a short
        # orphan second chip reads as a layout bug, not a design choice.
        hook_lines = []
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
            # No size gave a balanced result: keep the smallest balanced wrap.
            hook_font = _font(22, kufi=False)
            hook_lines = _wrap(draw, hook_clean, hook_font, usable - 30, max_lines=2)
        for line in hook_lines:
            y = _chip(draw, text_right, y, line, hook_font) + 10
    elif subtitle:
        sub_font = _font(30, kufi=False)
        for line in _wrap(draw, subtitle, sub_font, usable, max_lines=1):
            _draw_shadow_text(draw, (text_right, y + 6), line, sub_font, (190, 224, 205))
            y += 44

    # Vertical covers: balance the lower area with a mini candle strip so the
    # bottom of the frame is never an empty green void.
    if vertical and y < height - 180:
        strip = [margin, height - 250, width - margin, height - 96]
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

    # Official circular logo (skipped automatically if already present)
    try:
        import brand_logo
        img = brand_logo.overlay_on_pil_image(
            img, corner='top-left' if not vertical else 'top-right',
            fraction=0.17 if not vertical else 0.20)
    except Exception:
        pass
    buf = io.BytesIO()
    img.convert('RGB').save(buf, format='JPEG', quality=90)
    return buf.getvalue()


def render_reel_cover_art(title, hook='', width=720, height=1280):
    """Vertical illustrated reel cover (same engine, vertical layout)."""
    return render_illustrated_cover(title, '', hook, width=width, height=height)
