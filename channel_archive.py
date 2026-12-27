"""Whole-channel reread: turn approved archive lessons into new content ideas.

This module is the native implementation of the requested capability:
"read back everything in the channel base (film, photo, audio, text) and
create ideas, films, photos and audio from those lessons".

It only reads records that the admin already approved or published
(the durable archive + assistant knowledge indexes written by
content_control.save_package). It never copies competitor content, never
publishes anything, and never invents market claims: every idea is an
educational brief tied to an approved source lesson, with the standard
risk note. All outputs are private review assets for the admin chat.

Pure functions only (no I/O): the caller fetches the index JSON files and
passes the parsed records in.
"""
import time
from collections import Counter

RISK_NOTE = 'صرفاً آموزشی؛ بدون سیگنال و تضمین سود'

# Topic clusters used to group lessons and spot coverage gaps. Each entry:
# (key, Persian label, keywords). Order matters only for tie-breaking.
TOPIC_CLUSTERS = (
    ('risk', 'مدیریت ریسک', ('ریسک', 'حد ضرر', 'ابطال', 'حجم', 'سرمایه', 'استاپ')),
    ('journal', 'ژورنال معاملاتی', ('ژورنال', 'ثبت', 'دفترچه', 'یادداشت', 'مرور')),
    ('session', 'سشن‌های بازار', ('سشن', 'لندن', 'نیویورک', 'فرانکفورت', 'توکیو', 'کلوز')),
    ('news', 'تقویم اقتصادی', ('خبر', 'تقویم', 'تورم', 'نرخ بهره', 'بانک مرکزی')),
    ('scenario', 'سناریو و برنامه', ('سناریو', 'برنامه', 'استراتژی', 'پلن')),
    ('psychology', 'روان‌شناسی معامله‌گر', ('روان', 'احساس', 'ترس', 'طمع', 'فومو', 'صبر', 'انضباط', 'ذهن')),
    ('lit', 'نقدینگی و LIT', ('نقدینگی', 'لیکوییدیتی', 'سویپ', 'اوردر بلاک', 'ایمبالانس', 'lit')),
    ('chart', 'تحلیل نمودار', ('نمودار', 'چارت', 'کندل', 'روند', 'حمایت', 'مقاومت')),
    ('basics', 'مبانی فارکس', ('فارکس', 'مبتدی', 'آموزش', 'بازار', 'معامله')),
)

# Output formats a lesson can be reborn as. The bot already renders all of
# these from one package (article, covers, platform images, audio, reel).
FORMATS = (
    ('article', 'مقاله سایت'),
    ('reel', 'ریلز آموزشی'),
    ('podcast', 'پادکست کوتاه'),
    ('carousel', 'کاروسل آموزشی'),
    ('quiz', 'کوییز و چالش'),
    ('checklist', 'چک‌لیست عملی'),
)

IDEA_TEMPLATES = (
    ('مقاله عمیق', 'مقاله آموزشی: {label} را از صفر تا چک‌لیست نهایی آموزش بده'),
    ('ریلز آموزشی', 'ریلز ۳۰ تا ۴۵ ثانیه‌ای: یک اشتباه رایج در {label} و اصلاح آن'),
    ('پادکست کوتاه', 'اپیزود صوتی کوتاه: روایت یک جلسه تمرینی {label} با مثال ثبت‌شده در ژورنال'),
    ('کاروسل آموزشی', 'کاروسل ۶ اسلایدی: مراحل {label} از آماده‌سازی تا مرور پایان روز'),
    ('کوییز و چالش', 'چالش آموزشی تعاملی درباره {label} با پاسخ تشریحی از آرشیو تأییدشده'),
    ('چک‌لیست عملی', 'چک‌لیست یک‌صفحه‌ای قبل از معامله برای {label}'),
)


def _text_of(record):
    parts = [str(record.get('title') or '')]
    parts.extend(str(k) for k in record.get('keywords', []) or [])
    parts.append(str(record.get('category') or ''))
    parts.append(str(record.get('text') or '')[:2000])
    return ' '.join(parts).lower()


def cluster_of(record):
    """Return the best topic-cluster key for one archive/knowledge record."""
    haystack = _text_of(record)
    best_key, best_hits = 'basics', -1
    for key, _label, keywords in TOPIC_CLUSTERS:
        hits = sum(1 for kw in keywords if kw.lower() in haystack)
        if hits > best_hits:
            best_key, best_hits = key, hits
    return best_key


def _label_for(key):
    for k, label, _kw in TOPIC_CLUSTERS:
        if k == key:
            return label
    return 'مبانی فارکس'


def summarize_archive(archive_records, knowledge_records):
    """Coverage summary: counts per cluster, thin/missing topics, top keywords."""
    records = [r for r in (archive_records or []) if isinstance(r, dict)]
    knowledge = [r for r in (knowledge_records or []) if isinstance(r, dict)]
    # Knowledge entries may duplicate archive ids; count lessons by id union.
    by_id = {}
    for record in records + knowledge:
        rid = record.get('id')
        if rid:
            by_id.setdefault(rid, record)
        else:
            by_id[id(record)] = record
    lessons = list(by_id.values())

    cluster_counts = Counter(cluster_of(r) for r in lessons)
    keyword_counts = Counter()
    for record in lessons:
        for kw in record.get('keywords', []) or []:
            keyword_counts[str(kw)] += 1

    coverage = []
    for key, label, _kw in TOPIC_CLUSTERS:
        count = int(cluster_counts.get(key, 0))
        coverage.append({
            'topic': key, 'label': label, 'lessons': count,
            'status': 'missing' if count == 0 else ('thin' if count < 3 else 'ok'),
        })
    return {
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'total_lessons': len(lessons),
        'archive_records': len(records),
        'knowledge_records': len(knowledge),
        'coverage': coverage,
        'gaps': [c for c in coverage if c['status'] in ('missing', 'thin')],
        'top_keywords': [k for k, _n in keyword_counts.most_common(15)],
        'note': 'فقط آموزش‌های تأییدشده/منتشرشده خوانده می‌شوند؛ خروجی برای بازبینی مدیر است و خودکار منتشر نمی‌شود.',
    }


def _cover_brief_for(topic_key, title, hook):
    """Deterministic cover prompt for the existing cover_art engine."""
    return {
        'topic': topic_key,
        'title': title,
        'hook': hook,
        'sizes': {'website_cover': [1200, 630], 'reel_cover': [720, 1280]},
        'instruction': 'کاور موضوع‌محور با موتور cover_art ساخته شود؛ عنوان فارسی برجسته و قلاب روی چیپ طلایی.',
    }


def build_ideas(archive_records, knowledge_records, max_ideas=12):
    """Create fresh content ideas from approved lessons (gaps first)."""
    summary = summarize_archive(archive_records, knowledge_records)
    records = [r for r in (archive_records or []) if isinstance(r, dict)]
    knowledge = [r for r in (knowledge_records or []) if isinstance(r, dict)]
    by_id = {}
    for record in records + knowledge:
        rid = record.get('id') or id(record)
        by_id.setdefault(rid, record)
    lessons = list(by_id.values())
    by_cluster = {}
    for record in lessons:
        by_cluster.setdefault(cluster_of(record), []).append(record)

    ideas = []
    # 1) Fill coverage gaps first (missing, then thin), two formats each.
    for gap in summary['gaps']:
        label = gap['label']
        for fmt_name, template in IDEA_TEMPLATES[:2]:
            title = template.format(label=label)
            hook = f'قبل از هر معامله در {label} این نکته را بررسی کنید'
            ideas.append({
                'kind': 'gap-fill', 'format': fmt_name, 'topic': gap['topic'],
                'title': title, 'hook': hook,
                'source_lessons': [str(r.get('id')) for r in by_cluster.get(gap['topic'], [])[:3]],
                'cover_brief': _cover_brief_for(gap['topic'], title, hook),
                'platforms': ['website', 'telegram', 'instagram', 'youtube'],
                'status': 'idea', 'risk_note': RISK_NOTE,
            })
    # 2) Reborn strong lessons into new formats (one new format per lesson,
    #    rotating so the same lesson is not repeated in the same format).
    ranked = sorted(lessons, key=lambda r: len(r.get('keywords', []) or []), reverse=True)
    used_formats = Counter()
    for record in ranked:
        if len(ideas) >= max_ideas:
            break
        topic = cluster_of(record)
        label = _label_for(topic)
        fmt_name, template = IDEA_TEMPLATES[used_formats[topic] % len(IDEA_TEMPLATES)]
        used_formats[topic] += 1
        base_title = str(record.get('title') or '').strip()
        title = template.format(label=label)
        hook = (f'از آموزش «{base_title}» یک درس تازه: {label}')[:90] if base_title else f'درس تازه امروز: {label}'
        ideas.append({
            'kind': 'lesson-reborn', 'format': fmt_name, 'topic': topic,
            'title': title, 'hook': hook,
            'source_lessons': [str(record.get('id'))],
            'cover_brief': _cover_brief_for(topic, title, hook),
            'platforms': ['website', 'telegram', 'instagram', 'youtube'],
            'status': 'idea', 'risk_note': RISK_NOTE,
        })
    return {
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'summary': summary,
        'ideas': ideas[:max_ideas],
        'policy': 'ایده‌ها فقط از آرشیو تأییدشده مدیر ساخته می‌شوند؛ قبل از تولید و انتشار باید توسط مدیر بررسی شوند.',
    }


def competitor_gap_ideas(archive_records, competitor_items):
    """Suggest original angles where competitors cover a topic we lack.

    competitor_items: public items with title/platform only. We never copy
    competitor text; we only map their topics onto our coverage gaps.
    """
    summary = summarize_archive(archive_records, [])
    gap_topics = {c['topic'] for c in summary['gaps']}
    suggestions = []
    for item in competitor_items or []:
        if not isinstance(item, dict):
            continue
        probe = {'title': item.get('title', ''), 'keywords': [], 'text': ''}
        topic = cluster_of(probe)
        if topic in gap_topics:
            suggestions.append({
                'competitor_title': str(item.get('title') or '')[:120],
                'platform': item.get('platform', 'public-web'),
                'our_gap_topic': topic,
                'suggested_angle': f'زاویه آموزشی اصیل و مستقل برای «{_label_for(topic)}» از روی آرشیو خودمان؛ بدون کپی از رقیب',
                'risk_note': RISK_NOTE,
            })
    return {
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'suggestions': suggestions[:10],
        'policy': 'فقط موضوع و شکاف پوشش گزارش می‌شود؛ متن رقیب کپی یا بازنشر نمی‌شود.',
    }
