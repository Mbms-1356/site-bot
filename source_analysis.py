"""Source-evidence analysis layer for the Forexin content factory.

Before any output is generated, every upload (image, video, audio, PDF,
document or plain text) is read carefully and reduced to an evidence brief:
what the source actually says/shows, its real topic, the usable facts, what
is uncertain, and whether it already carries the brand logo. Downstream
generation (article, hooks, reel script, covers) is then constrained to
that brief, so outputs stay on-topic and never invent facts.

Pattern adapted (reimplemented, no third-party code copied) from the
evidence-first workflows of:
- video-understand (whitetowerai/cut-as-code): build the shared evidence
  layer once, keep observations in source time, leave editorial decisions
  to downstream steps.
- video-content-analysis (gasserane/personal-skills): manifest-led artefact
  pack from one source file.
- ai-multimodal (mrgoonie/claudekit-skills): unified multimodal reading.
- extracting-pdf-text (letta-ai/skills): text layer first, OCR fallback
  for scanned pages.
"""
import re

MAX_BRIEF_CHARS = 6000


def _clean(value, limit=0):
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    return text[:limit] if limit else text


def _sentences(text, limit=8):
    clean = re.sub(r'\s+', ' ', str(text or '')).strip()
    parts = [x.strip() for x in re.split(r'(?<=[.!؟؛])\s+', clean) if x.strip()]
    return parts[:limit]


def _has_brand_logo(data):
    """Best-effort: does this image/video frame already carry our logo?"""
    if not data:
        return False
    try:
        import io
        from PIL import Image
        import brand_logo
        return bool(brand_logo.has_brand_logo(Image.open(io.BytesIO(data))))
    except Exception:
        return False


def build_evidence(kind='', caption='', ocr_text='', visual_analysis='',
                   transcript='', extracted_text='', frame_analyses=None,
                   image_bytes=None, frame_bytes=None):
    """Reduce one upload to a structured evidence brief.

    All inputs are optional raw readings of the same source. The brief
    separates confirmed facts from uncertain parts so the article writer
    cannot silently upgrade a guess into a claim.
    """
    frame_analyses = [x for x in (frame_analyses or []) if x and str(x).strip()]
    confirmed = []
    uncertain = []
    for label, value in (
        ('متن ورودی', caption),
        ('متن استخراج‌شده از تصویر یا سند', ocr_text or extracted_text),
        ('مشاهدات بصری تصویر', visual_analysis),
        ('رونویسی صوت یا ویدیو', transcript),
    ):
        cleaned = _clean(value, 4000)
        if cleaned:
            confirmed.append(f'{label}: {cleaned}')
    for index, analysis in enumerate(frame_analyses, 1):
        cleaned = _clean(analysis, 2500)
        if cleaned:
            confirmed.append(f'مشاهده فریم {index} ویدیو: {cleaned}')

    raw_all = ' '.join(confirmed)
    # Honesty guard: OCR/vision output that admits illegibility stays
    # uncertain instead of becoming a confident fact downstream.
    if re.search(r'ناخوانا|نامطمئن|قابل تشخیص نیست|مشخص نیست', raw_all):
        uncertain.append('بخشی از ورودی ناخوانا یا نامطمئن است؛ در خروجی نباید به‌عنوان واقعیت قطعی بیان شود.')
    if not confirmed:
        uncertain.append('از ورودی متن یا مشاهده قابل‌اعتماد استخراج نشد.')

    logo_present = _has_brand_logo(image_bytes)
    if not logo_present and frame_bytes:
        for frame in frame_bytes:
            if _has_brand_logo(frame):
                logo_present = True
                break

    sentences = _sentences(' '.join(
        _clean(x, 3000) for x in (caption, ocr_text, extracted_text, transcript)
        if x and str(x).strip()))
    topic_hints = sentences[:3]

    brief = {
        'kind': kind or 'unknown',
        'has_brand_logo': logo_present,
        'confirmed': confirmed,
        'uncertain': uncertain,
        'topic_hints': topic_hints,
        'source_chars': len(raw_all),
    }
    brief['prompt_block'] = render_evidence_prompt(brief)
    return brief


def render_evidence_prompt(brief):
    """Render the brief as the evidence block injected into make_article."""
    if not brief:
        return ''
    lines = [
        'لایه شواهد ورودی (فقط بر اساس همین شواهد بنویس؛ موضوع دیگری قاطی نکن):',
        f'نوع ورودی: {brief.get("kind", "unknown")}',
        f'لوگوی برند روی خود ورودی هست: {"بله" if brief.get("has_brand_logo") else "خیر"}',
    ]
    for item in brief.get('confirmed', []):
        lines.append('- مشاهده قطعی: ' + item[:1500])
    for item in brief.get('uncertain', []):
        lines.append('- نامطمئن: ' + item)
    for hint in brief.get('topic_hints', []):
        lines.append('- سرنخ موضوعی: ' + hint[:300])
    lines.append(
        'قواعد الزامی: عنوان، بدنه، قلاب و سناریوی ریلز فقط درباره موضوع همین '
        'ورودی باشد؛ چیزی که در شواهد نیست (عدد، بروکر، سود، پیش‌بینی یا '
        'سیگنال) اضافه نکن؛ اگر بخشی نامطمئن است آن را قطعی ننویس.')
    return '\n'.join(lines)[:MAX_BRIEF_CHARS]


def attach_evidence(package, brief):
    """Store the brief on the package (compact, review-visible)."""
    if not package or not brief:
        return package
    source = package.setdefault('source', {})
    source['evidence'] = {
        'kind': brief.get('kind', ''),
        'has_brand_logo': bool(brief.get('has_brand_logo')),
        'source_chars': int(brief.get('source_chars') or 0),
        'confirmed_count': len(brief.get('confirmed') or []),
        'uncertain': list(brief.get('uncertain') or []),
        'topic_hints': list(brief.get('topic_hints') or [])[:3],
    }
    return package
