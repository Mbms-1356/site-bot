"""Operations-panel keyboards and dashboard text for the content bot.

This module is presentation-only: it defines inline keyboards and renders
status summaries from the already-loaded private draft index. It performs no
I/O and never publishes anything. All callback_data values stay within
Telegram's 1-64 byte limit and use only callback buttons (no URL buttons),
so the private-review flow cannot leak a public link.
"""

# Root operations panel. One clear entry per job instead of overlapping menus.
MAIN_MENU = {'inline_keyboard': [
    [{'text': '🏠 داشبورد عملیات', 'callback_data': 'dashboard'}],
    [{'text': '📥 دریافت محتوا', 'callback_data': 'intake'},
     {'text': '📝 پیش‌نویس‌ها', 'callback_data': 'drafts'}],
    [{'text': '🧪 کیفیت و سلامت', 'callback_data': 'quality-panel'},
     {'text': '🧾 تحویل و پلتفرم‌ها', 'callback_data': 'platforms'}],
    [{'text': '📅 تحقیق و تقویم', 'callback_data': 'ops-panel'},
     {'text': '📊 وضعیت کارخانه', 'callback_data': 'control'}],
    [{'text': '📚 راهنما', 'callback_data': 'help'},
     {'text': '🔄 بررسی کانال Base', 'callback_data': 'status'}],
]}

INTAKE_MENU = {'inline_keyboard': [
    [{'text': '📝 متن', 'callback_data': 'intake-text'},
     {'text': '🖼 عکس', 'callback_data': 'intake-image'}],
    [{'text': '🎬 فیلم', 'callback_data': 'intake-video'},
     {'text': '🎙 صوت', 'callback_data': 'intake-audio'}],
    [{'text': '📄 PDF / Word', 'callback_data': 'intake-document'}],
    [{'text': '🔙 پنل اصلی', 'callback_data': 'main'}],
]}

QUALITY_MENU = {'inline_keyboard': [
    [{'text': '🧪 گزارش کیفیت', 'callback_data': 'quality-panel'},
     {'text': '📝 پیش‌نویس‌ها', 'callback_data': 'drafts'}],
    [{'text': '🚫 موارد مسدودشده', 'callback_data': 'quality-blocked'},
     {'text': '🩺 سلامت سیستم', 'callback_data': 'health'}],
    [{'text': '🔁 خطاهای اخیر', 'callback_data': 'errors'},
     {'text': '🏠 داشبورد', 'callback_data': 'dashboard'}],
]}

OPERATIONS_MENU = {'inline_keyboard': [
    [{'text': '🔎 تحقیق و ایده', 'callback_data': 'research'},
     {'text': '👥 تحلیل رقبا', 'callback_data': 'competitors'}],
    [{'text': '📅 تقویم محتوا', 'callback_data': 'calendar'},
     {'text': '📣 رشد قانونی', 'callback_data': 'growth'}],
    [{'text': '🧾 صف تحویل دستی', 'callback_data': 'publishing'},
     {'text': '📊 تحلیل عملکرد', 'callback_data': 'analytics'}],
    [{'text': '🗂 آرشیو تأییدشده', 'callback_data': 'archive'},
     {'text': '🧠 دانش چت‌بات', 'callback_data': 'knowledge'}],
    [{'text': '🎨 دارایی بصری', 'callback_data': 'visual-assets'},
     {'text': '❓ تحلیل سؤال‌ها', 'callback_data': 'question-insights'}],
    [{'text': '🔙 پنل اصلی', 'callback_data': 'main'}],
]}

# Settings / system menu (kept name for backward-compatible callbacks).
CONTROL_MENU = {'inline_keyboard': [
    [{'text': '🏠 داشبورد', 'callback_data': 'dashboard'},
     {'text': '🧪 کنترل کیفیت', 'callback_data': 'quality-panel'}],
    [{'text': '🩺 سلامت سیستم', 'callback_data': 'health'},
     {'text': '🔁 خطاهای اخیر', 'callback_data': 'errors'}],
    [{'text': '🔐 فضای خصوصی', 'callback_data': 'storage-status'},
     {'text': '🔐 آمادگی GitHub App', 'callback_data': 'github-app'}],
    [{'text': '🧾 صف تحویل دستی', 'callback_data': 'publishing'},
     {'text': '📋 دستورات سریع', 'callback_data': 'commands'}],
    [{'text': '🔙 پنل اصلی', 'callback_data': 'main'}],
]}

COMMANDS_MENU = {'inline_keyboard': [
    [{'text': '🏠 داشبورد', 'callback_data': 'dashboard'},
     {'text': '🔄 وضعیت', 'callback_data': 'status'}],
    [{'text': '📊 کنترل', 'callback_data': 'control'},
     {'text': '📝 پیش‌نویس‌ها', 'callback_data': 'drafts'}],
    [{'text': '📥 دریافت محتوا', 'callback_data': 'intake'},
     {'text': '🧪 کیفیت', 'callback_data': 'quality-panel'}],
    [{'text': '🧾 تحویل دستی', 'callback_data': 'platforms'},
     {'text': '📚 راهنما', 'callback_data': 'help'}],
]}

ALL_MENUS = (MAIN_MENU, INTAKE_MENU, QUALITY_MENU, OPERATIONS_MENU,
             CONTROL_MENU, COMMANDS_MENU)


def _count(index, *statuses):
    return sum(1 for x in index if x.get('status') in statuses)


def dashboard_text(index, failures=0):
    """Render the one-screen operations dashboard from the private index."""
    waiting = _count(index, 'waiting_for_approval', 'draft', 'draft_ready', 'received')
    analyzing = _count(index, 'analyzing', 'rendering')
    approved = _count(index, 'approved')
    published = _count(index, 'published')
    rejected = _count(index, 'rejected')
    failed = _count(index, 'failed', 'needs_edit')
    low = sum(1 for x in index if int(x.get('score') or 0) < 90)
    return (
        '🏠 داشبورد عملیات Forexin\n\n'
        f'📥 در صف دریافت/تحلیل: {waiting + analyzing}\n'
        f'⏳ منتظر بررسی و تأیید شما: {waiting}\n'
        f'✅ بررسی‌شده و تحویل‌داده‌شده: {approved}\n'
        f'🚀 ثبت‌شده به‌عنوان منتشرشده قبلی: {published}\n'
        f'🧪 امتیاز زیر ۹۰: {low} | 🚫 ردشده: {rejected}\n'
        f'⚠️ خطا/نیازمند اصلاح: {failed + int(failures or 0)}\n\n'
        '🔒 همه پیش‌نویس‌ها اول به همین گفت‌وگوی خصوصی و مخزن خصوصی می‌آیند.\n'
        'ربات هیچ محتوایی را در سایت، کانال یا شبکه‌های اجتماعی منتشر نمی‌کند.\n'
        'ربات چیزی را خودش منتشر نمی‌کند؛ متن، کپشن، عکس، صوت و فیلم همین‌جا تحویل داده می‌شوند و انتشار دستی با خودتان است.'
    )
