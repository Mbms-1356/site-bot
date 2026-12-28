"""Shared content-package schema for the Forexin content factory."""
import hashlib
import re
import time
from typing import Any, Dict, List
from quality_gate import audit_package
from brand_config import BRAND, branded_cta

PLATFORMS = ('website', 'podcast', 'instagram', 'telegram', 'whatsapp', 'tiktok', 'youtube', 'linkedin', 'x')

# Official platform symbol that must lead each platform's own output
# (admin rule, 2026-12-27): the Instagram output starts with the Instagram
# symbol, the YouTube output with the YouTube symbol, etc. These symbols
# belong ONLY to their own platform output — never inside the trade-report
# caption (trade_report.py), which carries no social links/handles at all.
PLATFORM_SYMBOLS = {
    'instagram': '📷 اینستاگرام | FOREXIN.TURKASLANI',
    'youtube': '▶️ یوتیوب | FOREXIN.TURKASLANI',
    'telegram': '✈️ تلگرام | FOREXIN.TURKASLANI',
    'whatsapp': '💬 واتساپ | FOREXIN.TURKASLANI',
    'tiktok': '🎵 تیک‌تاک | FOREXIN.TURKASLANI',
    'linkedin': '💼 لینکدین | FOREXIN.TURKASLANI',
    'x': '𝕏 | FOREXIN.TURKASLANI',
    'website': '🌐 وب‌سایت | FOREXIN.TURKASLANI',
    'podcast': '🎧 پادکست | FOREXIN.TURKASLANI',
}


def slugify(value: str) -> str:
    value = re.sub(r'[^a-zA-Z0-9 -]', '', value or '').lower().strip().replace(' ', '-')
    return value[:70] or 'forexin-content-' + str(int(time.time()))


def source_id(source_link: str, source_text: str) -> str:
    raw = (source_link or '') + '\n' + (source_text or '')[:2000]
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]


def _hashtag(value: str) -> str:
    value = re.sub(r'[^\wآ-ی]+', '', str(value or ''), flags=re.UNICODE)
    return '#' + value[:32] if value else ''


def _hashtags(title: str, keywords: List[Any]) -> List[str]:
    base = ['#فارکس', '#LIT', '#مدیریت_ریسک', '#روانشناسی_ترید', '#آموزش_معامله_گری']
    generated = [_hashtag(x) for x in [title] + list(keywords[:4])]
    result = []
    for tag in base + generated:
        if tag and tag not in result:
            result.append(tag)
    return result[:10]


def _body_text(body) -> str:
    parts = []
    for item in body or []:
        if isinstance(item, dict):
            parts.append(str(item.get('heading', '')) + ' ' + str(item.get('content', '')))
        else:
            parts.append(str(item))
    return ' '.join(parts).strip()


def _first_sentences(text: str, count: int = 1, limit: int = 110) -> str:
    clean = re.sub(r'\s+', ' ', text or '').strip()
    sentences = [x.strip() for x in re.split(r'(?<=[.!؟؛])\s+', clean) if x.strip()]
    return ' '.join(sentences[:count])[:limit].strip()


def _clean_heading(heading: str) -> str:
    h = str(heading or '').strip()
    # Strip leading numbering such as "1)", "۱.", "۳ -" so hooks read naturally.
    h = re.sub(r'^[0-9۰-۹٠-٩]+[\s.)\]:؛\-]*', '', h)
    h = re.sub(r'^[^\wآ-ی]+', '', h).strip()
    h = re.sub(r'\s+', ' ', h)
    h = h.rstrip(' ؟.!؛:')
    return h[:60].strip()


def _short_phrase(text: str, limit: int = 45) -> str:
    """Trim to a word boundary so a hook never ends mid-word or mid-topic."""
    clean = re.sub(r'\s+', ' ', str(text or '')).strip().rstrip(' .،؛:')
    if len(clean) <= limit:
        return clean
    cut = clean[:limit].rsplit(' ', 1)[0]
    cut = cut.strip().rstrip(' .،؛:')
    # Never end on a dangling conjunction/preposition: back off one word.
    dangling = {'و', 'یا', 'که', 'را', 'در', 'به', 'از', 'با', 'برای', 'تا', 'هم'}
    words = cut.split()
    while len(words) > 3 and words[-1] in dangling:
        words.pop()
    return ' '.join(words).rstrip(' .،؛:')


def _full_body_text(body, limit: int = 6000) -> str:
    """Complete article body as clean copy-paste text (no markdown artifacts).

    Headings and contents are joined with line breaks so the delivered
    caption/text is the full article, not just a one-line excerpt.
    """
    parts = []
    for item in body or []:
        if isinstance(item, dict):
            heading = re.sub(r'\s+', ' ', str(item.get('heading', '') or '')).strip()
            content = str(item.get('content', '') or '').strip()
            if heading:
                parts.append(heading)
            if content:
                parts.append(content)
        else:
            text = str(item or '').strip()
            if text:
                parts.append(text)
    text = '\n\n'.join(parts).strip()
    # Strip markdown residue so copy-paste never carries **/#/backticks.
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)
    text = re.sub(r'(?m)^#{1,6}\s*', '', text)
    text = text.replace('**', '').replace('`', '')
    return text[:limit].strip()


def _clean_copy_text(text: str) -> str:
    """Remove markdown/symbol residue so delivered text copies cleanly."""
    t = str(text or '')
    t = re.sub(r'\*\*([^*]+)\*\*', r'\1', t)
    t = re.sub(r'(?m)^#{1,6}\s*', '', t)
    t = t.replace('**', '').replace('`', '')
    t = re.sub(r'[ \t]+', ' ', t)
    t = re.sub(r'\n{3,}', '\n\n', t)
    return t.strip()


def _topic_visual_brief(title: str, body, excerpt: str = ''):
    """Smart topic-specific image brief: full related background + headline.

    Prompt-writing is topic-aware (admin request 2026-12-28): it detects
    the topic scene, the mood (caution / calm / urgency / curiosity), the
    background picture (topic texture + subject-side motif), and builds a SEPARATE
    composition prompt per platform size (safe areas differ: reel UI zone,
    YouTube thumbnail crop, square crop...). The local Pillow engine draws
    the same brief: topic-texture background + soft motif halo behind the
    focal card + centred headline panel.
    """
    try:
        import cover_art
        scene, badge, palette = cover_art.detect_topic(title, excerpt, _body_text(body)[:400])
    except Exception:
        scene, badge = 'chart', 'تحلیل بازار فارکس'
    # Per-topic smart brief: focal scene, FULL-FRAME background picture,
    # mood, palette (fa/en), English scene sentence.
    _BRIEFS = {
        'risk': ('سپر محافظتی بزرگ با تیک تأیید بالای خط حد ضرر قرمز',
                 'پس‌زمینه تمام‌قاب: حلقه‌های محافظتی محو و خط حد ضرر قرمز در پایین قاب با هاله طلایی',
                 'احتیاط و کنترل', 'سبز تیره عمیق و طلایی',
                 'a protective shield with a check mark above a red stop-loss line',
                 'deep green and gold'),
        'journal': ('دفترچه ژورنال باز با چک‌لیست تیک‌خورده و مداد',
                    'پس‌زمینه تمام‌قاب: خطوط دفترچه و تیک‌های محو در کل قاب، حس میز مطالعه گرم',
                    'آرام و منظم', 'قهوه‌ای گرم تیره و طلایی',
                    'an open trading journal notebook with a ticked checklist and a pencil',
                    'warm dark brown and gold'),
        'session': ('ساعت بزرگ با نمایش هم‌پوشانی سشن لندن و نیویورک',
                    'پس‌زمینه تمام‌قاب: حلقه‌های ساعت و کمان‌های سشن در کل قاب با درخشش آبی',
                    'پویا و زمانی', 'سرمه‌ای عمیق و آبی و طلایی',
                    'a large clock showing London and New York session overlap',
                    'deep navy blue and gold'),
        'news': ('تقویم اقتصادی با زنگ هشدار و روزهای خبر برجسته',
                 'پس‌زمینه تمام‌قاب: شبکه تقویم محو با خانه‌های خبر برجسته در کل قاب',
                 'هوشیاری و انتظار', 'آلویی تیره و قرمز ملایم و طلایی',
                 'an economic calendar page with a warning bell and highlighted news days',
                 'deep plum red and gold'),
        'scenario': ('دو راه منشعب از یک نقطه روی نمودار؛ اصلی سبز و جایگزین قرمز',
                     'پس‌زمینه تمام‌قاب: دو مسیر نورانی منشعب در کل قاب از یک مبدأ مشترک',
                     'تصمیم‌گیری', 'بنفش تیره و طلایی',
                     'a branching fork of two chart routes, green main path and red alternative',
                     'deep violet and gold'),
        'psychology': ('نیم‌رخ آرام معامله‌گر با نمودار کندلی ثابت در ذهن',
                       'پس‌زمینه تمام‌قاب: حلقه‌های ذهنی محو و موج آرام ذهن در کل قاب',
                       'آرام و متمرکز', 'کهربایی گرم و طلایی',
                       'a calm trader head silhouette with a steady candlestick chart inside',
                       'warm amber and gold'),
        'lit': ('قیمت در حال سویپ به ناحیه نقدینگی بالا و برگشت از اردربلاک',
                'پس‌زمینه تمام‌قاب: کندل‌های بزرگ محو با ناحیه نقدینگی فیروزه‌ای بالا و اردربلاک قرمز پایین',
                'آموزشی و دقیق', 'فیروزه‌ای تیره و طلایی',
                'price sweeping into a highlighted liquidity zone then reversing from an order block',
                'deep teal and gold'),
        'chart': ('نمودار کندلی تمیز با نواحی حمایت و مقاومت و خط روند طلایی',
                  'پس‌زمینه تمام‌قاب: کندل‌های بزرگ محو و خط روند طلایی مورب در کل قاب',
                  'تحلیلی و دقیق', 'سبز تیره و طلایی',
                  'a clean candlestick chart with support and resistance zones and a golden trend line',
                  'dark green and gold'),
        'basics': ('سه پله صعودی یادگیری با نمودار کوچک',
                   'پس‌زمینه تمام‌قاب: پله‌های صعودی محو و کندل‌های کوچک در کل قاب',
                   'تشویقی و دوستانه', 'فیروزه‌ای تیره و طلایی',
                   'three ascending learning steps with a small candlestick chart',
                   'dark teal and gold'),
    }
    (scene_fa, bg_fa, mood_fa, palette_fa, en_scene, en_palette) = _BRIEFS.get(
        scene, ('نمودار کندلی تمیز با خط روند طلایی',
                'پس‌زمینه تمام‌قاب: کندل‌های بزرگ محو و خط روند طلایی در کل قاب',
                'تحلیلی و دقیق', 'سبز تیره و طلایی',
                'a clean candlestick chart with a golden trend line', 'dark green and gold'))
    _mood_en = {
        'احتیاط و کنترل': 'cautious and controlled', 'آرام و منظم': 'calm and organized',
        'پویا و زمانی': 'dynamic and time-aware', 'هوشیاری و انتظار': 'alert and anticipating',
        'تصمیم‌گیری': 'decision-making', 'آرام و متمرکز': 'serene and focused',
        'آموزشی و دقیق': 'educational and precise', 'تحلیلی و دقیق': 'analytical and precise',
        'تشویقی و دوستانه': 'encouraging and friendly',
    }.get(mood_fa, 'analytical and precise')
    hook_text = ''
    try:
        _hooks = make_hooks(title, body, excerpt)
        hook_text = _hooks[0] if _hooks else ''
    except Exception:
        hook_text = ''
    # Per-platform composition (safe areas differ per platform).
    _SIZES = {
        'website_cover': ('سایت 1200×630 افقی', 'سوژه چپ، پنل تیتر راست، حاشیه امن کامل'),
        'instagram_portrait': ('اینستاگرام عمودی 1080×1350', 'صحنه بالا، تیتر وسط، ناحیه پایینی خالی از متن مهم'),
        'instagram_square': ('اینستاگرام مربع 1080×1080', 'سوژه مرکزی، تیتر بالا/راست، برش مربعی بدون ازدست‌رفتن سوژه'),
        'reels_story': ('ریلز/استوری 1080×1920 عمودی', 'سوژه بالا، تیتر وسط، پایین قاب (ناحیه دکمه‌های UI) کاملاً خالی و تیره'),
        'youtube_thumbnail': ('بندانگشتی یوتیوب 1280×720', 'سوژه بزرگ چپ با کنتراست بالا، تیتر راست درشت، خوانا در اندازه کوچک'),
    }
    visual_prompt_fa = (
        f'کاور آموزشی حرفه‌ای Forexin درباره «{title}» — صحنه اصلی: {scene_fa}؛ {bg_fa}. '
        f'حس‌وحال: {mood_fa}. ترکیب‌بندی: پس‌زمینه تصویری مرتبط با بافت موضوعی در کل قاب و نقش‌مایهٔ محو بزرگ پشت سوژه (نه گرادیان خالی)، فضای آرام و تیره پشت پنل تیتر، '
        f'تصویرسازی سه‌بعدی تمیز و مدرن سوژه در سمت چپ/بالا، پنل تیره نیمه‌شفاف در سمت راست برای تیتر فارسی بزرگ؛ '
        f'پالت رنگی {palette_fa}؛ نورپردازی سینمایی نرم، کنتراست بالا، جزئیات شارپ، سایه ملایم، حس اعتماد و حرفه‌ای‌گری؛ '
        f'بدون هیچ متن، عدد، حروف یا لوگوی جعلی در تصویر (تیتر فارسی بعداً با فونت واقعی روی کاور گذاشته می‌شود)؛ '
        f'بدون وعده سود، بدون سیگنال خرید/فروش، بدون نمودار با داده جعلی خوانا.'
    )
    if hook_text:
        visual_prompt_fa += f' قلاب/پیام کلیدی کاور: «{hook_text}»'
    def _en_prompt(size_key='website_cover'):
        label_fa, comp_fa = _SIZES[size_key]
        vertical = size_key in ('instagram_portrait', 'reels_story')
        layout_en = ('vertical poster layout, subject in the upper area, '
                     'headline panel in the middle, bottom area kept dark and empty'
                     if vertical else
                     'horizontal poster layout, subject on the left, headline panel on the right')
        return (
            f'Premium forex education poster illustration about "{str(title)[:120]}", '
            f'main scene: {en_scene}, related background picture: faint topic texture across the frame '
            f'plus a large soft motif echo behind the subject only, calm dark space behind the headline panel (not an empty gradient), '
            f'topic badge "{badge}", palette {en_palette}, mood: {_mood_en}, '
            f'modern premium fintech 3D-flat illustration, soft cinematic lighting, '
            f'high contrast, sharp clean details, golden rim light, {layout_en}, '
            f'safe margins on all sides, poster-grade clarity at thumbnail size, '
            f'no text, no letters, no numbers, no fake logo, no watermark, no buy/sell signal, '
            f'no profit promise, no readable fake chart data, no stock-photo look'
        )
    visual_prompt_en = (
        _en_prompt('website_cover')
    )
    negative = ('text, letters, numbers, fake logo, watermark, buy/sell signal arrow with profit claim, '
                'stacked coins, cash, luxury car, generic stock photo, blurry, low contrast, cluttered')
    per_size = {}
    for _k, (_label, _comp) in _SIZES.items():
        per_size[_k] = {
            'label': _label, 'composition_fa': _comp,
            'prompt_fa': visual_prompt_fa + f' چیدمان این سایز ({_label}): {_comp}.',
            'prompt_en': _en_prompt(_k),
            'negative_prompt': negative,
        }
    return {
        'scene': scene, 'badge': badge,
        'prompt_fa': visual_prompt_fa,
        'prompt_en': visual_prompt_en,
        'negative_prompt': negative,
        'hook': hook_text,
        'mood_fa': mood_fa, 'mood_en': _mood_en,
        'background_fa': bg_fa,
        'per_size': per_size,
    }


def make_hooks(title: str, body, excerpt: str = ''):
    """Short, cover-safe hooks derived from this article only.

    Each hook stays under ~90 characters so it fits a vertical cover slide
    without overflow, and never mixes in another topic.
    """
    headings = []
    for item in body or []:
        if isinstance(item, dict) and item.get('heading'):
            clean_h = _clean_heading(item['heading'])
            if clean_h and clean_h not in headings:
                headings.append(clean_h)
    text = _body_text(body) or excerpt
    # Lead sentence comes from section contents only, never from numbered
    # headings, so a hook can never leak "۱)" style numbering.
    contents = []
    for item in body or []:
        if isinstance(item, dict):
            contents.append(str(item.get('content', '')).strip())
        else:
            contents.append(str(item).strip())
    content_text = ' '.join(x for x in contents if x) or text
    lead = _short_phrase(_first_sentences(content_text, count=1, limit=200), 72)
    hooks = []
    if len(headings) >= 2:
        # Cap the whole hook at 78 chars so it fits the cover in 2 lines.
        first_hook = (
            f'قبل از ورود فقط دو سؤال: {_short_phrase(headings[0], 28)}؟ '
            f'بعدش: {_short_phrase(headings[1], 26)}؟')
        hooks.append(_short_phrase(first_hook, 78))
    if lead:
        candidate = f'بیشتر اشتباه‌ها از کجا شروع می‌شوند؟ {lead}'
        hooks.append(candidate if len(candidate) <= 95 else lead)
    if len(headings) >= 3:
        hooks.append(f'قدم اول را اشتباه بروید، بقیه برعکس می‌شود: {_short_phrase(headings[0], 42)}')
    elif headings:
        hooks.append(f'اول این را مشخص کنید: {_short_phrase(headings[0], 45)}')
    hooks.append('از کجا بفهمید تحلیل‌تان آماده اجراست؟')
    seen, out = set(), []
    for h in hooks:
        h = _short_phrase(re.sub(r'\s+', ' ', h).strip(), 95)
        if h and h not in seen:
            seen.add(h)
            out.append(h)
    return out[:5]


def build_reel_script(article, title: str = ''):
    """Complete standalone vertical narration from the article itself."""
    body = article.get('body') or []
    # Narrate section contents only: headings are already carried by the
    # opening hook, and repeating them makes the reel sound stitched-together.
    contents = []
    for item in body:
        if isinstance(item, dict):
            contents.append(str(item.get('content', '')).strip())
        else:
            contents.append(str(item).strip())
    body_text = ' '.join(x for x in contents if x) or _body_text(body)
    excerpt = article.get('excerpt') or article.get('description', '')
    hooks = make_hooks(title, body, excerpt)
    opening = hooks[0] if hooks else title
    parts = [opening]
    if body_text:
        parts.append(body_text[:1800])
    elif excerpt:
        parts.append(excerpt[:1200])
    parts.append('جمع‌بندی آموزشی: قبل از ورود، سناریوی اصلی و جایگزین، سطح ابطال و اندازه ریسک را مکتوب کنید؛ اگر قیمت سطح ابطال را رد کرد، منتظر ستاپ جدید بمانید.')
    parts.append('این محتوا آموزشی است، نه سیگنال خرید یا فروش و نه تضمین سود. ادامه مطلب و چک‌لیست کامل در متن کامل آمده است.')
    script = ' '.join(re.sub(r'\s+', ' ', x).strip() for x in parts if x and str(x).strip())
    return script[:3200]


def make_package(article: Dict[str, Any], source_link: str, source_text: str,
                 transcript: str = '', audio_url: str = '') -> Dict[str, Any]:
    title = article.get('title', 'آموزش جدید Forexin')
    slug = slugify(article.get('slug') or title)
    excerpt = article.get('excerpt') or article.get('description', '')
    keywords = article.get('keywords') or []
    body = article.get('body') or []
    script = article.get('podcast_script') or excerpt
    reel_script = article.get('reel_script') or excerpt
    description = article.get('description') or excerpt[:155]
    seo_title = (article.get('seo_title') or title)[:60]
    seo_description = description[:155]
    tags = _hashtags(title, keywords)
    hashtag_text = ' '.join(tags)
    risk_notice = '⚠️ این محتوا صرفاً آموزشی است و توصیه معاملاتی یا تضمین سود نیست.'
    cta = branded_cta()
    # Each platform output leads with its own official symbol (see
    # PLATFORM_SYMBOLS). The symbol is a short header line, never a link
    # dump, and it is added only to that platform's own text.
    def _lead(platform):
        symbol = PLATFORM_SYMBOLS.get(platform, '')
        return (symbol + '\n') if symbol else ''
    # Rich topic-specific visual brief (replaces the old generic one-liner).
    _brief = _topic_visual_brief(title, body, excerpt)
    visual_prompt = _brief['prompt_fa']
    visual_prompt_en = _brief['prompt_en']
    full_body = _full_body_text(body) or _clean_copy_text(excerpt)
    main_text = full_body or _clean_copy_text(excerpt)
    hooks = make_hooks(title, body, excerpt)
    for fallback in ('از کجا بفهمید تحلیل‌تان آماده اجراست؟',
                     'قبل از ورود، سناریو و ریسک را مکتوب کنید.',
                     'اول تقویم و سشن‌ها را مشخص کنید.'):
        if len(hooks) >= 3:
            break
        if fallback not in hooks:
            hooks.append(fallback)
    if not reel_script or len(reel_script) < 220:
        reel_script = build_reel_script(article, title)
    # Copy-ready FULL captions: complete article body, not a one-line excerpt.
    # Each starts with its own platform symbol and ends with CTA + risk notice.
    # Trade-report captions never come from here (trade_report.py has no links).
    _tags_line = hashtag_text
    instagram_caption = _clean_copy_text(
        _lead('instagram') + hooks[0] + '\n\n' + main_text + '\n\n' +
        'ذخیره کنید و برای مرور دوباره بفرستید.\n\n' + (_tags_line + '\n\n' if _tags_line else '') +
        cta + '\n\n' + risk_notice)
    telegram_text = _clean_copy_text(
        _lead('telegram') + '📌 ' + title + '\n\n' + main_text + '\n\n' +
        (_tags_line + '\n\n' if _tags_line else '') +
        cta + '\n\n' + risk_notice)
    whatsapp_text = _clean_copy_text(
        _lead('whatsapp') + 'سلام؛ یک نکته کاربردی درباره «' + title + '»:\n\n' +
        main_text[:2200] + '\n\n' + 'اگر مفید بود، برای مرور بعدی ذخیره‌اش کنید.\n' +
        cta + '\n' + risk_notice)
    tiktok_caption = _clean_copy_text(
        _lead('tiktok') + hooks[1] + '\n\n' + main_text[:1800] + '\n\n' +
        (_tags_line + '\n\n' if _tags_line else '') + risk_notice)
    youtube_description = _clean_copy_text(
        _lead('youtube') + title + '\n\n' + main_text + '\n\n' +
        (_tags_line + '\n\n' if _tags_line else '') +
        cta + '\n\n' + risk_notice)
    linkedin_text = _clean_copy_text(
        _lead('linkedin') + 'یادداشت آموزشی\n\n' + title + '\n\n' + main_text[:2600] + '\n\n' +
        'پرسش برای گفت‌وگو: شما این نکته را در ژورنال خود چگونه ثبت می‌کنید؟\n\n' +
        cta + '\n\n' + risk_notice)
    x_text = _clean_copy_text(
        _lead('x') + hooks[2] + '\n\n' + main_text[:1200] + '\n\n' +
        (_tags_line + '\n\n' if _tags_line else '') + risk_notice)
    return {
        'schema_version': '1.2',
        'id': source_id(source_link, source_text),
        'slug': slug,
        'status': 'draft',
        'created_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'brand': {'name': BRAND['name'], 'links': BRAND.copy(),
                  'logo_url': BRAND['logo_url'],
                  'logo_instruction': 'فقط از لوگوی رسمی تأییدشده استفاده شود؛ لوگوی ساختگی تولید نشود.'},
        'source': {'url': source_link, 'text': source_text[:4000], 'transcript': transcript[:12000]},
        'article': {'title': title, 'description': description, 'excerpt': excerpt,
                    'keywords': keywords, 'category': article.get('category', 'آموزش'), 'body': body},
        'seo': {'title': seo_title, 'description': seo_description, 'slug': slug,
                'keywords': keywords, 'canonical_path': 'articles/' + slug + '.html',
                'image_alt': 'تصویر آموزشی درباره ' + title,
                'hashtags': tags},
        'podcast': {'script': script, 'audio_url': audio_url},
        'short_video': {'hooks': hooks, 'script': reel_script[:3200], 'duration_seconds': None,
                        'caption_overlay': title, 'cover_text': title, 'cta': cta,
                        'safe_frame': '720x1280 subtitle lower-middle 55-70% height, bottom UI zone clear',
                        'structure': 'hook cover slide first, body tip slides, CTA last slide'},
        'visuals': {
            'status': 'draft_only',
            'cover_prompt': visual_prompt,
            'cover_prompt_en': visual_prompt_en,
            'negative_prompt': _brief['negative_prompt'],
            'scene': _brief['scene'],
            'badge': _brief['badge'],
            'cover_hook': _brief['hook'],
            'background': _brief.get('background_fa', ''),
            'mood': _brief.get('mood_fa', ''),
            'thumbnail_text': title[:48],
            'alt_text': 'کاور آموزشی درباره ' + title,
            'assets': {
                'website_cover': {'width': 1200, 'height': 630, 'ratio': '1.91:1', 'prompt': _brief['per_size']['website_cover']['prompt_fa'], 'prompt_en': _brief['per_size']['website_cover']['prompt_en'], 'negative_prompt': _brief['negative_prompt']},
                'instagram_portrait': {'width': 1080, 'height': 1350, 'ratio': '4:5', 'prompt': _brief['per_size']['instagram_portrait']['prompt_fa'], 'prompt_en': _brief['per_size']['instagram_portrait']['prompt_en'], 'negative_prompt': _brief['negative_prompt']},
                'instagram_square': {'width': 1080, 'height': 1080, 'ratio': '1:1', 'prompt': _brief['per_size']['instagram_square']['prompt_fa'], 'prompt_en': _brief['per_size']['instagram_square']['prompt_en'], 'negative_prompt': _brief['negative_prompt']},
                'reels_story': {'width': 1080, 'height': 1920, 'ratio': '9:16', 'prompt': _brief['per_size']['reels_story']['prompt_fa'], 'prompt_en': _brief['per_size']['reels_story']['prompt_en'], 'negative_prompt': _brief['negative_prompt']},
                'youtube_thumbnail': {'width': 1280, 'height': 720, 'ratio': '16:9', 'prompt': _brief['per_size']['youtube_thumbnail']['prompt_fa'], 'prompt_en': _brief['per_size']['youtube_thumbnail']['prompt_en'], 'negative_prompt': _brief['negative_prompt']},
            },
            'generation': {'provider': 'pending', 'approved_by': None, 'approved_at': None},
        },
        'platforms': {
            'instagram': {'caption': instagram_caption, 'hashtags': tags},
            'telegram': {'text': telegram_text, 'hashtags': tags},
            'whatsapp': {'text': whatsapp_text, 'hashtags': tags[:6]},
            'tiktok': {'caption': tiktok_caption, 'hashtags': tags[:8]},
            'youtube': {'title': seo_title, 'description': youtube_description, 'tags': keywords, 'hashtags': tags},
            'linkedin': {'text': linkedin_text, 'hashtags': tags[:6]},
            'x': {'text': x_text, 'hashtags': tags[:5]},
        },
        'quality': {'score': 0, 'checks': {'source_present': bool(source_text or transcript),
                    'has_title': bool(title), 'has_description': bool(article.get('description')),
                    'has_keywords': len(keywords) >= 3, 'has_body': len(body) >= 3,
                    'risk_notice_required': True}, 'needs_review': True},
        'publishing': {'website': 'draft_only', 'social': 'draft_only', 'approved_by': None, 'approved_at': None},
    }


def score_package(package: Dict[str, Any]) -> int:
    checks = package.get('quality', {}).get('checks', {})
    audit = audit_package(package)
    checks['risk_language'] = audit['passed']
    passed = sum(bool(v) for v in checks.values())
    total = max(len(checks), 1)
    score = min(round(100 * passed / total), int(audit.get('score', 0)))
    package.setdefault('quality', {})['score'] = score
    package['quality']['audit'] = audit
    package['quality']['needs_review'] = (
        score < 90 or audit['blocked'] or not all(audit.get('checks', {}).values()))
    package['quality']['blocked'] = audit['blocked']
    return score
