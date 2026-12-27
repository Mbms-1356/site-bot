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
    [{'text': '📊 گزارش معامله', 'callback_data': 'intake-trade'}],
    [{'text': '📥 دریافت محتوا', 'callback_data': 'intake'},
     {'text': '📝 پیش‌نویس‌ها', 'callback_data': 'drafts'}],
    [{'text': '🧪 کیفیت و سلامت', 'callback_data': 'quality-panel'},
     {'text': '🧾 تحویل و پلتفرم‌ها', 'callback_data': 'platforms'}],
    [{'text': '📅 تحقیق و تقویم', 'callback_data': 'ops-panel'},
     {'text': '📊 وضعیت کارخانه', 'callback_data': 'control'}],
    [{'text': '📚 راهنما', 'callback_data': 'help'},
     {'text': '🧭 راهنمای دکمه‌ها', 'callback_data': 'button-guide'}],
    [{'text': '🔄 بررسی کانال Base', 'callback_data': 'status'}],
]}

INTAKE_MENU = {'inline_keyboard': [
    [{'text': '📝 متن', 'callback_data': 'intake-text'},
     {'text': '🖼 عکس', 'callback_data': 'intake-image'}],
    [{'text': '🎬 فیلم', 'callback_data': 'intake-video'},
     {'text': '🎙 صوت', 'callback_data': 'intake-audio'}],
    [{'text': '📊 گزارش معامله', 'callback_data': 'intake-trade'}],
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
    [{'text': '📖 بازخوانی آرشیو کانال', 'callback_data': 'channel-reread'},
     {'text': '💡 ایده از آرشیو', 'callback_data': 'archive-ideas'}],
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


# ---------------------------------------------------------------------------
# Button guide: one plain-language line per button, shown by the
# "🧭 راهنمای دکمه‌ها" button (callback: button-guide) and /help.
# ---------------------------------------------------------------------------
BUTTON_GUIDE = (
    '🧭 راهنمای دکمه‌های ربات Forexin\n\n'
    '🏠 داشبورد عملیات — شمارش پیش‌نویس‌ها: در صف، منتظر بررسی شما، بررسی‌شده، ردشده و خطاها؛ وضعیت کلی در یک نگاه.\n'
    '📥 دریافت محتوا — ساخت بسته جدید از متن، عکس، فیلم، صوت یا PDF/Word که همین‌جا می‌فرستید.\n'
    '📝 متن — متن آموزشی را به‌صورت پیام بفرستید؛ مقاله، کپشن‌ها، صوت، ریلز و کاور ساخته و همین‌جا تحویل می‌شود.\n'
    '🖼 عکس — عکس بفرستید؛ نوشته داخل عکس (OCR) و تحلیل بصری خوانده و به مقاله تبدیل می‌شود.\n'
    '🎬 فیلم — فیلم آموزشی بفرستید؛ گفتار آن به متن تبدیل و بسته کامل ساخته می‌شود.\n'
    '🎙 صوت — فایل صوتی یا وویس بفرستید؛ متن، مقاله، پادکست و کپشن‌ها ساخته می‌شود.\n'
    '📄 PDF / Word — فایل را بفرستید؛ متن استخراج و به بسته محتوا تبدیل می‌شود.\n'
    '📊 گزارش معامله — فقط کپشن سیگنال (بدون محتواسازی): عکس چارت TradingView را بفرستید؛ لوگوی دایره‌ای روی خود چارت می‌نشیند و کپشن فارسی طبق پرامپت ثابت از روی خطوط SL/ENTER/TP و برچسب‌های هم‌رنگ محور ساخته می‌شود (جهت و فاصله ورود تا استاپ/هدف و R:R دقیق حساب می‌شود). برای «آپدیت سیگنال» در کپشن بنویسید آپدیت، برای نتیجه بنویسید تی‌پی خورد/حد ضرر خورد. فقط همین‌جا تحویل داده می‌شود، ربات منتشر نمی‌کند.\n'
    '📝 پیش‌نویس‌ها — آخرین بسته‌های ساخته‌شده با وضعیت و امتیاز کیفیت؛ برای هرکدام مشاهده، بررسی یا رد.\n'
    '👁 مشاهده — پیش‌نمایش همان پیش‌نویس (عنوان، توضیح و وضعیت) بدون انتشار.\n'
    '✅ بررسی شد — فقط ثبت می‌کند که شما آن را بررسی کرده‌اید؛ ربات چیزی منتشر نمی‌کند.\n'
    '🚫 رد — پیش‌نویس رد می‌شود و فقط در مخزن خصوصی می‌ماند.\n'
    '🧪 کیفیت و سلامت — گزارش کیفیت، موارد مسدودشده، سلامت سیستم و خطاهای اخیر.\n'
    '🧪 گزارش کیفیت — امتیاز و چک‌های کیفیت بسته‌های اخیر.\n'
    '🚫 موارد مسدودشده — بسته‌های با امتیاز زیر ۹۰ یا مسدود؛ اول این‌ها را اصلاح کنید.\n'
    '🩺 سلامت سیستم — بررسی زنده اتصال‌ها (تلگرام، گیت‌هاب، کلیدها) و آخرین آفست.\n'
    '🔁 خطاهای اخیر — آخرین خطاهای ثبت‌شده برای پیگیری دستی.\n'
    '🧾 تحویل و پلتفرم‌ها — وضعیت تحویل دستی؛ ربات در سایت/کانال/شبکه‌ها منتشر نمی‌کند و انتشار با خودتان است.\n'
    '🧭 پنل عملیاتی — تحقیق، رقبا، تقویم، رشد، صف تحویل، آرشیو، دانش و تحلیل سؤال‌ها.\n'
    '🔎 تحقیق و ایده — ایده‌های روز از منابع عمومی (فقط برای تحقیق؛ قبل از استفاده بررسی و بازنویسی شود).\n'
    '👥 تحلیل رقبا — مقایسه محتوای عمومی رقبای تنظیم‌شده؛ بدون کپی و بدون پیام خصوصی.\n'
    '📅 تقویم محتوا — برنامه هفتگی تولید محتوا بر اساس ایده‌های ثبت‌شده.\n'
    '📣 رشد قانونی — برنامه جذب اختیاری مخاطب با محتوای عمومی؛ بدون اسپم و پیام خصوصی.\n'
    '🧾 صف تحویل دستی — بسته‌های آماده بررسی شما؛ ربات منتشر نمی‌کند، شما دستی منتشر می‌کنید.\n'
    '📊 تحلیل عملکرد — خلاصه تعداد بسته‌ها و میانگین امتیاز کیفیت.\n'
    '🗂 آرشیو تأییدشده — بسته‌های بررسی‌شده (مقاله، کپشن، صوت، پرامپت و قالب کاور).\n'
    '🧠 دانش چت‌بات — نمایه محتوای مجاز برای پاسخ‌گویی چت‌بات؛ فقط از موارد تأییدشده.\n'
    '📖 بازخوانی آرشیو کانال — همه آموزش‌های تأییدشده کانال Base (متن، عکس، فیلم و صوتِ ثبت‌شده در آرشیو) را می‌خواند و پوشش موضوعی و شکاف‌های آموزشی را گزارش می‌دهد؛ چیزی منتشر نمی‌شود.\n'
    '💡 ایده از آرشیو — از همان آموزش‌های تأییدشده، ایده‌های تازه برای مقاله، ریلز، پادکست، کاروسل، کوییز و چک‌لیست می‌سازد؛ فقط برای بررسی مدیر.\n'
    '🎨 دارایی بصری — وضعیت کاورها و قالب‌های تصویری آماده تولید (لوگوی دایره‌ای روی همه خروجی‌ها).\n'
    '❓ تحلیل سؤال‌ها — سؤال‌های بی‌پاسخ کاربران و کاندیدای FAQ/چالش برای تأیید شما.\n'
    '📊 وضعیت کارخانه — خلاصه مرکز کنترل محتوا (تعدادها و وضعیت‌ها).\n'
    '🔐 فضای خصوصی — بررسی اتصال مخزن خصوصی پیش‌نویس‌ها و توکن staging.\n'
    '🔐 آمادگی GitHub App — چک‌لیست اتصال GitHub App (App ID، کلید خصوصی، نصب).\n'
    '📋 دستورات سریع — میانبرهای /start و /status و /control و /drafts.\n'
    '📚 راهنما — همین راهنمای کلی و فرمان‌های متنی.\n'
    '🔄 وضعیت — کارخانه محتوا فعال است و کانال Base را در اجرای بعدی بررسی می‌کند.\n'
    '🔄 بررسی کانال Base — بررسی محتوای جدید کانال Base در اجرای بعدی ربات.\n'
    '🔙 پنل اصلی — برگشت به منوی اصلی.\n'
    '🏠 داشبورد — برگشت به داشبورد عملیات.\n\n'
    '🔒 قانون طلایی: ربات هرچه بسازد فقط همین‌جا در گفت‌وگوی خصوصی تحویل می‌دهد و هیچ‌چیز را منتشر نمی‌کند؛ انتشار دستی با خودتان است.\n'
    '🆓 حالت رایگان: متن و ویژن از مدل‌های رایگان، صدا از edge-tts رایگان و کاور از رندر محلی؛ هیچ سرویس پولی لازم نیست.\n'
    '⌨️ فرمان‌های متنی: /start پنل اصلی | /help راهنما | /status وضعیت | /control کنترل | /drafts پیش‌نویس‌ها'
)

HELP_TEXT = (
    '🦁 پنل عملیاتی Forexin — تحویل دستی، بدون انتشار خودکار\n\n'
    'هرچه ربات تولید می‌کند (متن مقاله، کپشن‌ها، عکس و کاور با لوگوی دایره‌ای، صوت و ریلز) فقط همین‌جا در گفت‌وگوی خصوصی شما تحویل داده می‌شود. ربات هیچ‌چیز را در سایت، کانال یا شبکه‌های اجتماعی منتشر نمی‌کند؛ شما بررسی می‌کنید و خودتان دستی منتشر می‌کنید.\n\n'
    'شروع سریع:\n'
    '۱) 📥 دریافت محتوا را بزنید و متن/عکس/فیلم/صوت/PDF بفرستید.\n'
    '۲) بسته کامل + کاور با لوگو همین‌جا می‌آید.\n'
    '۳) 📝 پیش‌نویس‌ها را باز کنید، 👁 مشاهده بزنید، اگر درست بود ✅ بررسی شد.\n'
    '۴) انتشار را خودتان دستی انجام دهید.\n\n'
    'برای ایده تازه از آموزش‌های قبلی کانال: «📖 بازخوانی آرشیو کانال» و «💡 ایده از آرشیو» در پنل عملیاتی.\n\n'
    'برای توضیح تک‌تک دکمه‌ها، دکمه «🧭 راهنمای دکمه‌ها» را بزنید.'
)
