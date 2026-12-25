# پنل عملیاتی ربات محتوا `@ForexinTurkaslaniContentBot`

## چه چیزی بازطراحی شد

دکمه‌های ربات از چند منوی هم‌پوشان به یک پنل عملیاتی واحد تبدیل شدند. منطق اجرایی
(صف خصوصی پایدار، پیش‌نمایش در گفت‌وگوی خصوصی مدیر، Quality Gate با حداقل امتیاز ۹۰ و
تأیید انسانی قبل از هر انتشار) بدون تغییر حفظ شده و فقط لایهٔ نمایش و مسیریابی دکمه‌ها
به ماژول جدا منتقل شد:

- `content_panel.py` — همهٔ کیبوردها و متن داشبورد (بدون I/O، بدون انتشار).
- `platform_adapters.py` — وضعیت اتصال اینستاگرام، لینکدین، تیک‌تاک، وردپرس و یوتیوب
  به‌صورت dry-run؛ انتشار خارجی تا زمان تنظیم credential واقعی خاموش است.
- `content_agent.py` — فقط callbackهای جدید `dashboard`، `intake` و `platforms` اضافه شد؛
  مسیر تأیید/رد/مشاهده و انتشار وب‌سایت و کانال دست‌نخورده ماند.

## ساختار پنل

| دکمه | کار |
|---|---|
| 🏠 داشبورد عملیات | شمارش صف، منتظر بررسی، بررسی‌شده/تحویل‌داده‌شده، منتشرشده قبلی و خطاها در یک نگاه |
| 📥 دریافت محتوا | زیرمنوی متن / عکس / فیلم / صوت / PDF-Word |
| 📝 پیش‌نویس‌ها | آخرین بسته‌ها با دکمه مشاهده، تأیید، رد |
| 🧪 کیفیت و سلامت | گزارش کیفیت، موارد مسدود، سلامت سیستم، خطاهای اخیر |
| 🧾 تحویل دستی | وضعیت تحویل در همین ربات؛ ربات چیزی منتشر نمی‌کند و انتشار دستی با مدیر است |
| 📅 تحقیق و تقویم | تحقیق زنده، تحلیل رقبا، تقویم محتوا، رشد قانونی |
| 📊 وضعیت کارخانه | خلاصه مرکز کنترل محتوا |
| 📚 راهنما / 🔄 بررسی کانال Base | راهنمای کار و وضعیت بررسی کانال |

دکمه‌های قدیمی (`hub`, `main`, `control`, `commands`, `help`, `ops-panel`,
`quality-panel`, `intake-*`, `status`, `storage-status`, `health`, `errors`,
`publishing`, `analytics`, `visual-assets`, `github-app`, `research`, `calendar`,
`competitors`, `growth`, `archive`, `knowledge`, `question-insights`) همچنان کار می‌کنند؛
پیام‌های قدیمی ربات هم قابل استفاده می‌مانند.

## قاعدهٔ انتشار (بدون تغییر)

1. محتوا (از گفت‌وگوی خصوصی مدیر یا کانال Base) اول وارد صف خصوصی پایدار می‌شود.
2. پیش‌نمایش کامل — متن، کپشن اینستاگرام/تلگرام/واتساپ/تیک‌تاک/یوتیوب/لینکدین/X، صوت و ریلز —
   در همین گفت‌وگوی خصوصی ارسال می‌شود.
3. انتشار وب‌سایت و کانال فقط بعد از تأیید صریح مدیر و عبور Quality Gate انجام می‌شود.
4. اینستاگرام، لینکدین و تیک‌تاک فعلاً فقط کپشن آماده می‌کنند؛ انتشار واقعی نیازمند
   credential و بررسی اپ در هر پلتفرم است (پایین).

## اتصال آیندهٔ پلتفرم‌ها (بر اساس مستندات رسمی، بررسی‌شده در 2026-12-25)

- **اینستاگرام** — حساب Professional، اپ Meta با App Review و مجوز
  `instagram_content_publish` (یا `instagram_business_content_publish`)، رسانه روی URL
  عمومی، جریان container ← publish، سقف ۱۰۰ پست در ۲۴ ساعت.
  متغیرها: `INSTAGRAM_ACCESS_TOKEN`، `INSTAGRAM_USER_ID`.
- **لینکدین** — اپ لینکدین با مجوز `w_member_social` یا `w_organization_social`
  (برای صفحهٔ سازمانی نقش ADMINISTRATOR / CONTENT_ADMIN / DIRECT_SPONSORED_CONTENT_POSTER لازم است)،
  هدر `Linkedin-Version`.
  متغیرها: `LINKEDIN_ACCESS_TOKEN`، `LINKEDIN_AUTHOR_URN`.
- **تیک‌تاک** — اپ در Developer Portal با Content Posting API و Direct Post روشن، scope
  به نام `video.publish`، پرس‌وجوی Creator Info قبل از هر پست؛ تا قبل از audit اپ، پست‌ها
  فقط خصوصی دیده می‌شوند و رسانه باید روی دامنهٔ تأییدشده باشد.
  متغیرها: `TIKTOK_ACCESS_TOKEN`، `TIKTOK_OPEN_ID`.
- **وب‌سایت (وردپرس، اختیاری)** — REST API با `POST /wp/v2/posts` و Application Password؛
  مسیر فعلی GitHub Pages بعد از تأیید مدیر فعال است.
  متغیرها: `WP_SITE_URL`، `WP_USERNAME`، `WP_APP_PASSWORD`.

## فایل‌های حذف‌شده (پس از بررسی وابستگی)

فقط فایل‌هایی حذف شدند که GitHub اصلاً آن‌ها را اجرا نمی‌کند و هیچ ارجاع کدی ندارند:

- `.github/workflows/.github/workflows/signals.yml` و `sitebot.yml` — workflow تودرتو؛
  در `gh workflow list` وجود ندارند.
- `.github/workflows/collect.yml␉` و `collect2.yml␉` — پسوند فایل کاراکتر باریک Unicode
  (U+2009) دارد؛ GitHub آن‌ها را به‌عنوان workflow نمی‌شناسد و در فهرست فعال نیستند.

حذف **نشدند**: فایل‌های WAV (`faq_fa.wav`، `guide_fa.wav`) و کاورهای `assets/*.png`
چون در `bot.py`/`bot2.py`/`session_publisher.py` ارجاع runtime دارند؛ فایل‌های state و
`admin.json` هم دست نخوردند.

## مهارت‌های بررسی‌شده (با راهنمای find-skills)

جست‌وجو با `npx skills find` برای «telegram bot»، «instagram social media»،
«linkedin publishing»، «tiktok video»، «wordpress website seo» و
«python testing retry webhook» انجام شد (دسامبر ۲۰۲۶). نتیجه:

- هیچ مهارت شخص ثالثی برای این پروژه توصیه یا نصب نشد. بیشتر گزینه‌های تلگرام برای
  grammy یا چارچوب‌های دیگر نوشته شده‌اند و با `pyTelegramBotAPI` فعلی سازگار نیستند؛
  گزینه‌های شبکه‌های اجتماعی عمدتاً ابزار اسکرپ/رشد هستند، نه انتشار رسمی با API.
- هشدار امنیتی دسامبر ۲۰۲۶ (StepSecurity) نشان داد شمار نصب و رتبه در skills.sh قابل
  جعل است و مهارت‌های جعلی با نام‌های آشنا بدافزار پخش کرده‌اند؛ به همین دلیل هیچ
  نصبی بدون بازبینی کامل `SKILL.md` و اسکریپت‌ها انجام نمی‌شود.
- مهارت `find-skills` خودِ Vercel (`vercel-labs/skills`) قبلاً نصب و بررسی شده و مبنای
  همین ارزیابی است.
- اگر در آینده مهارت مشخصی مد نظر باشد، باید منبع و مقصد دقیق آن اعلام شود تا پس از
  بازبینی فایل‌ها نصب شود؛ مهارت دستورالعملی قابلیت اجرایی به بات اضافه نمی‌کند و
  جایگزین اتصال API نیست.

## اجرا و تست

- اجرای زمان‌بندی‌شدهٔ فعلی: هر ۶ ساعت (`content-agent.yml`) با سقف ۶ ساعت GitHub Actions؛
  polling کوتاه‌مدت برای پاسخ‌گویی سریع دکمه‌ها.
- تست‌ها: `python3 -m unittest discover -s tests` — شامل تست‌های جدید پنل
  (`tests/test_content_ops_panel.py`).
