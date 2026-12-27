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
    visual_prompt = (f'کاور آموزشی حرفه‌ای درباره «{title}» برای برند Forexin؛ فضای مالی مدرن، '
                     'رنگ‌های سبز تیره و طلایی، نمودار انتزاعی بدون عدد جعلی، نورپردازی تمیز، '
                     'بدون وعده سود، بدون سیگنال خرید یا فروش، بدون لوگوی ساختگی، فضای خالی امن برای تیتر فارسی؛ '
                     'در صورت وجود لوگوی رسمی، همان لوگو را در گوشه امن کاور استفاده کن.')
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
    instagram_caption = (_lead('instagram') + hooks[0] + '\n\n' + excerpt + '\n\n' +
                         'ذخیره کنید و برای مرور دوباره بفرستید.\n\n' + cta + '\n\n' + risk_notice)
    telegram_text = (_lead('telegram') + '📌 ' + title + '\n\n' + excerpt + '\n\n' +
                     'نکته کلیدی: قبل از هر تصمیم، سناریو و ریسک را مکتوب کنید.\n\n' +
                     cta + '\n\n' + risk_notice)
    whatsapp_text = (_lead('whatsapp') + 'سلام؛ یک نکته کوتاه و کاربردی درباره «' + title + '»:\n\n' +
                     excerpt[:650] + '\n\n' + 'اگر مفید بود، برای مرور بعدی ذخیره‌اش کنید.\n' +
                     cta + '\n' + risk_notice)
    tiktok_caption = (_lead('tiktok') + hooks[1] + '\n\n' + excerpt[:500] + '\n\n' +
                      'ادامه توضیح در محتوای کامل.\n' + risk_notice)
    youtube_description = (_lead('youtube') + title + '\n\n' + excerpt + '\n\n' +
                           'در این ویدئو، موضوع از نگاه آموزشی و ریسک‌محور بررسی می‌شود.\n\n' +
                           cta + '\n\n' + risk_notice)
    linkedin_text = (_lead('linkedin') + 'یادداشت آموزشی\n\n' + title + '\n\n' + excerpt + '\n\n' +
                     'پرسش برای گفت‌وگو: شما این نکته را در ژورنال خود چگونه ثبت می‌کنید؟\n\n' +
                     cta + '\n\n' + risk_notice)
    x_text = (_lead('x') + hooks[2] + '\n\n' + excerpt[:240] + '\n\n' + risk_notice)
    return {
        'schema_version': '1.1',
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
            'thumbnail_text': title[:48],
            'alt_text': 'کاور آموزشی درباره ' + title,
            'assets': {
                'website_cover': {'width': 1200, 'height': 630, 'ratio': '1.91:1', 'prompt': visual_prompt},
                'instagram_portrait': {'width': 1080, 'height': 1350, 'ratio': '4:5', 'prompt': visual_prompt},
                'instagram_square': {'width': 1080, 'height': 1080, 'ratio': '1:1', 'prompt': visual_prompt},
                'reels_story': {'width': 1080, 'height': 1920, 'ratio': '9:16', 'prompt': visual_prompt},
                'youtube_thumbnail': {'width': 1280, 'height': 720, 'ratio': '16:9', 'prompt': visual_prompt},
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
