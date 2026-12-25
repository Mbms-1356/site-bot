"""Platform publishing adapters — disabled until real credentials exist.

Design rule (see docs/CONTENT_OPS_PANEL.fa.md): every external platform is an
adapter behind the same human-approval gate as Telegram/website. Until the
required API credentials and app review are configured, adapters only report
status and build a dry-run plan from the already-generated captions. They
never call a platform API and never publish.

Official requirements verified 2026-12-25:
- Instagram: professional account + Meta app review + permissions
  (instagram_content_publish / instagram_business_content_publish), media
  must be on a public URL, container -> publish flow, 100 posts/24h limit.
- LinkedIn: OAuth app with w_member_social or w_organization_social
  (organization needs an approved page role), Linkedin-Version header.
- TikTok: developer app + Content Posting API with Direct Post on,
  video.publish scope, creator-info query before posting, app audit before
  posts become public (unaudited = private-only), verified media domain.
- Website/WordPress: REST POST /wp/v2/posts can create drafts; the current
  site is GitHub Pages, which already publishes after approval.
"""
import os

# platform -> (required env vars, official prerequisite note)
_REQUIREMENTS = {
    'instagram': (
        ('INSTAGRAM_ACCESS_TOKEN', 'INSTAGRAM_USER_ID'),
        'حساب Professional + اپ Meta با بررسی و مجوز انتشار؛ رسانه باید URL عمومی داشته باشد.',
    ),
    'linkedin': (
        ('LINKEDIN_ACCESS_TOKEN', 'LINKEDIN_AUTHOR_URN'),
        'اپ لینکدین با مجوز w_member_social یا w_organization_social و نقش تأییدشده صفحه.',
    ),
    'tiktok': (
        ('TIKTOK_ACCESS_TOKEN', 'TIKTOK_OPEN_ID'),
        'اپ TikTok با Content Posting API و audit؛ تا قبل از audit پست فقط خصوصی دیده می‌شود.',
    ),
    'wordpress': (
        ('WP_SITE_URL', 'WP_USERNAME', 'WP_APP_PASSWORD'),
        'سایت وردپرسی با Application Password؛ فقط پیش‌نویس ساخته می‌شود، انتشار با تأیید جدا.',
    ),
    'youtube': (
        ('YOUTUBE_ACCESS_TOKEN',),
        'کانال یوتیوب و OAuth گوگل؛ فعلاً فقط توضیحات ویدیو آماده می‌شود.',
    ),
}


def platform_status(env=None):
    """Return configuration status per platform without exposing secrets."""
    env = os.environ if env is None else env
    status = {
        'telegram': {'configured': True, 'mode': 'manual_delivery_only',
                     'missing': [],
                     'note': 'ربات فقط خروجی را در گفت‌وگوی خصوصی تحویل می‌دهد؛ انتشار دستی با مدیر است.'},
        'website': {'configured': True, 'mode': 'manual_delivery_only',
                    'missing': [],
                    'note': 'ربات مقاله را منتشر نمی‌کند؛ متن کامل در گفت‌وگوی خصوصی تحویل داده می‌شود.'},
    }
    for name, (required, note) in _REQUIREMENTS.items():
        missing = [key for key in required if not str(env.get(key, '')).strip()]
        status[name] = {
            'configured': not missing,
            'mode': 'dry-run',
            'missing': missing,
            'note': note,
        }
    return status


def build_platform_plan(package, env=None):
    """Build a per-platform dry-run plan for an approved package.

    Captions come from content_package output. Nothing is sent anywhere:
    external_posting_enabled stays False until credentials exist AND the
    admin approves, exactly like publishing_orchestrator.build_publish_queue.
    """
    status = platform_status(env)
    platforms = package.get('platforms', {}) if isinstance(package, dict) else {}
    plan = []
    for name, info in status.items():
        source = platforms.get(name, {})
        has_caption = bool(source.get('caption') or source.get('text')
                           or source.get('description'))
        plan.append({
            'platform': name,
            'configured': info['configured'],
            'mode': info['mode'],
            'missing_env': info['missing'],
            'has_caption': has_caption,
            'note': info['note'],
        })
    return {
        'external_posting_enabled': False,
        'mode': 'safe-preview',
        'items': plan,
        'note': 'انتشار خارجی بدون اتصال API واقعی و تأیید مدیر انجام نمی‌شود.',
    }


def platform_status_text(env=None):
    """One-screen Persian summary for the platforms panel button."""
    status = platform_status(env)
    labels = {
        'telegram': 'تلگرام (کانال)', 'website': 'وب‌سایت',
        'instagram': 'اینستاگرام', 'linkedin': 'لینکدین',
        'tiktok': 'تیک‌تاک', 'wordpress': 'وردپرس', 'youtube': 'یوتیوب',
    }
    lines = ['🧾 تحویل دستی و پلتفرم‌ها', '']
    for name, label in labels.items():
        info = status[name]
        if info['mode'] == 'manual_delivery_only':
            lines.append(f'📥 {label}: تحویل در همین ربات — انتشار دستی با شما')
        elif info['configured']:
            lines.append(f'🟡 {label}: آماده اتصال (هنوز انتشار خودکار خاموش)')
        else:
            lines.append(f'⚪ {label}: متصل نیست — پیش‌نمایش و کپشن آماده می‌شود')
            lines.append(f'   نیازمند: {", ".join(info["missing"])}')
    lines.append('')
    lines.append('ربات چیزی منتشر نمی‌کند؛ همه خروجی‌ها همین‌جا تحویل داده می‌شوند و انتشار دستی با خودتان است.')
    return '\n'.join(lines)
