# معماری وبهوک و صف برای دو ربات تلگرام

برای دو ربات فعلی، پیشنهاد مناسب این است: **وبهوک سبک در Cloud Run، یک صف Cloud Tasks برای هر ربات، worker جدا از مسیر دریافت وبهوک، و ثبت پایدار `update_id` و پیشرفت کار در Firestore**. وبهوک باید دکمه را سریع acknowledge کند و کار اصلی را فقط پس از ثبت پایدار در صف واگذار کند. Cloud Tasks تحویل «حداقل یک‌بار» دارد؛ بنابراین ثبت رویداد و ارسال‌های خروجی همچنان به idempotency و مدیریت نتیجهٔ مبهم نیاز دارند.[1] [3]

## وضع فعلی و دلیل تغییر

در این مخزن، گردش دو ربات تعاملی هنوز با workflowهای زمان‌بندی‌شده اجرا می‌شود. این روش، تأخیر شروع را به فاصلهٔ polling وابسته می‌کند. فایل `webhook_server.py` هم route وبهوک دارد، اما update را همان‌جا به `process_new_updates()` می‌سپارد و منتظر پایان آن می‌ماند. مسیر فعلی فقط secret داخل URL را کنترل می‌کند؛ Telegram امکان ارسال هدر اختصاصی `X-Telegram-Bot-Api-Secret-Token` را هم دارد.[1]

Telegram برای یک ربات یا `getUpdates` و polling را می‌پذیرد یا `setWebhook` را؛ هم‌زمان نمی‌توان از هر دو روش استفاده کرد. پس cutover باید برای هر ربات جداگانه انجام شود و webhook با `getWebhookInfo` بررسی شود.[1] [2]

## مقایسهٔ گزینه‌ها

| گزینه | تأخیر پاسخ کاربر | پایداری و retry | ترتیب و جلوگیری از تکرار | تناسب با این دو ربات |
|---|---|---|---|---|
| Polling زمان‌بندی‌شدهٔ فعلی | وابسته به فاصلهٔ اجرای workflow؛ آغاز کار تا اجرای بعدی عقب می‌افتد | صف پایدارِ مستقل ندارد؛ بازیابی به state فعلی و اجرای بعدی وابسته است | پردازش هم‌زمان و رقابت بر سر state محدود است، اما تأخیر زیاد می‌ماند | فقط برای rollback یا پردازش‌های زمان‌بندی‌شده نگه داشته شود |
| Webhook مستقیم به Cloud Run، بدون صف | دریافت فوری است؛ ولی handler باید تا پایان کار پاسخ را نگه دارد | پاسخ ناموفق از endpoint باعث retry از سوی Telegram می‌شود؛ timeout و خطای بین ارسال و ثبت state می‌تواند تکرار بسازد.[1] | idempotency و recovery را باید خود برنامه بسازد | از polling بهتر است، اما برای OCR، GitHub، LLM یا چند API پشت یک درخواست مناسب نیست |
| Webhook → Cloud Tasks → Cloud Run worker | ingress می‌تواند پس از ثبت task سریع پاسخ دهد؛ worker بعداً کار می‌کند | enqueue پایدار، نرخ dispatch و retry قابل تنظیم، و مدیریت taskهای جداگانه دارد. تحویل حداقل یک‌بار است و اجرای تکراری ممکن است.[3] [4] | ساخت task با نام صریح dedupe می‌دهد؛ Cloud Tasks نام را تا ۲۴ ساعت پس از حذف task به خاطر می‌سپارد. ترتیب enqueue فقط best-effort است، نه تضمین سخت.[4] [8] | **پیشنهاد اصلی** برای دو ربات با کارهای مستقل و نرخ پایین تا متوسط |
| Webhook → Pub/Sub → worker | ingress سریع، سپس پردازش asynchronous | تحویل حداقل یک‌بار، retry و dead-letter topic دارد؛ dead-letter انتقال پیام best-effort است.[5] [6] | ordering key می‌تواند ترتیب را برای پیام‌های یک کلید حفظ کند، با شرط انتشار در یک region و فعال‌کردن ordering در subscription. redelivery یک پیام می‌تواند پیام‌های بعدی همان کلید را نیز دوباره تحویل دهد.[5] | وقتی fan-out به چند مصرف‌کننده، جریان رویداد بزرگ یا ordering key صریح لازم است؛ برای این دو ربات ساده معمولاً پیچیدگی اضافه دارد |

Cloud Tasks برای اجرای کار پس‌زمینه طراحی شده، نه برای منتظر نگه‌داشتن کاربر تا پایان نتیجه. بنابراین دکمه باید در مسیر ingress سریع acknowledge شود؛ کار اصلی به worker می‌رود.[3] [4] Cloud Run می‌تواند حداقل یک instance گرم نگه دارد تا cold start کمتر شود، اما instanceهای حداقل هزینهٔ idle دارند.[7]

## طرح پیشنهادی برای این مخزن

```text
Telegram
   │ HTTPS POST + X-Telegram-Bot-Api-Secret-Token
   ▼
Cloud Run webhook ingress (عمومی، کم‌کار، حداقل instance قابل تنظیم)
   ├── اعتبارسنجی هدر و بدنه
   ├── ساخت task با کلید bot_id:update_id
   └── acknowledge فوری callback_query
          │
          ├── queue-signals ──OIDC──► private worker signals
          └── queue-site    ──OIDC──► private worker site
                                      │
                                      ├── Firestore: inbox/idempotency/lease/progress
                                      └── Telegram, GitHub و سایر APIها
```

هر ingress باید ابتدا schema و هدر secret Telegram را بررسی کند. سپس task را در صف همان ربات بسازد. پاسخ موفق به Telegram فقط پس از پذیرفته‌شدن task توسط Cloud Tasks داده شود؛ در خطای queue پاسخ غیر 2xx داده شود تا Telegram بتواند update را دوباره بفرستد. Telegram مستند کرده که پاسخ غیر 2xx را ناموفق می‌داند و درخواست را تکرار می‌کند.[1]

برای `callback_query`، درخواست `answerCallbackQuery` را پیش از اجرای کارهای کند ارسال کنید. Telegram اجازه می‌دهد متد Bot API را مستقیماً در پاسخ webhook برگردانید، اما نتیجهٔ اجرای آن متد را به برنامه برنمی‌گرداند. اگر دانستن نتیجه مهم است، پس از enqueue یک call کوتاه `answerCallbackQuery` از ingress انجام دهید؛ اجرای عملیات واقعی همچنان در worker بماند.[1] [2]

Cloud Run worker باید private باشد و Cloud Tasks با service account و OIDC token آن را invoke کند. مستندات Google برای این الگو Cloud Tasks و worker HTTP در Cloud Run را پوشش می‌دهد.[3] برای هر ربات queue مستقل نگه دارید تا backlog یا rate limit یک ربات، دیگری را متوقف نکند. در شروع، concurrency را پایین بگیرید و ترتیب را با lease یا version check در Firestore کنترل کنید؛ Cloud Tasks ترتیب سخت تضمین نمی‌کند.[8]

از `bot_id + update_id` برای idempotency ورودی استفاده کنید. نام task را از hash این کلید بسازید تا retry همان update task تازه نسازد؛ نام‌های صریح در Cloud Tasks کمی تأخیر ساخت task اضافه می‌کنند و dedupe نام فقط پنجرهٔ محدود ۲۴ساعته دارد. بنابراین یک ledger پایدار در Firestore هم نگه دارید و تکمیل، retry، خطای نهایی و وضعیت نامعلوم را ثبت کنید.[4] [9]

برای ارسال خروجی به کانال، هر اثر جانبی را جدا ثبت کنید: `pending`، `sending`، `sent` و `unknown`. بعد از پاسخ موفق Telegram، `message_id` و checkpoint هر متن یا رسانه را ذخیره کنید. اگر timeout پس از ارسال رخ دهد یا ذخیرهٔ checkpoint شکست بخورد، نتیجه ممکن است نامعلوم باشد؛ آن مورد را کورکورانه تکرار نکنید. Telegram برای ارسال پیام از طرف ربات، کلید idempotency سمت کلاینت ارائه نمی‌کند؛ پس «دقیقاً یک‌بار» برای ارسال خارجی را نمی‌توان فقط با صف تضمین کرد. مورد `unknown` باید برای تطبیق یا بررسی انسانی نگه داشته شود.

پس از تمام‌شدن retryهای Cloud Tasks، task از صف حذف می‌شود. برای کار ناتمام، status شکست نهایی را در ledger حفظ کنید و گزارش یا reconciler برای بررسی و enqueue مجدد بسازید.[3] Pub/Sub در مقابل، dead-letter topic دارد؛ اما شمارش تلاش‌ها و انتقال به آن best-effort است و باید IAM آن نیز درست تنظیم شود.[6]

## Cutover و rollback

۱. ingress و worker را پیش از تغییر Telegram deploy کنید. endpoint وبهوک عمومی و worker خصوصی باشد. secret را هم در مسیر و هم با هدر Telegram کنترل کنید؛ token ربات فقط در Secret Manager بماند.

۲. برای هر ربات جداگانه webhook را با `secret_token` و `allowed_updates` لازم تنظیم کنید. `drop_pending_updates` را فعال نکنید. سپس `getWebhookInfo`، `/healthz` و یک callback واقعی را بررسی کنید.[1]

۳. پس از تأیید enqueue، پاسخ سریع callback، retry worker و ثبت ledger، workflow polling همان ربات را خاموش کنید. چون polling و webhook هم‌زمان کار نمی‌کنند، وضعیت هر دو روش را پیش و پس از cutover کنترل کنید.[1] [2]

۴. rollback با `deleteWebhook` و فعال‌کردن دوبارهٔ polling انجام می‌شود؛ pending updates را حذف نکنید. workflowهای GitHub را تا پایان آزمون انسانی به‌عنوان مسیر rollback نگه دارید.

## اسکریپت آزمون و یافته‌های آن

اسکریپت `tests/test_draft_retry_recovery.py` با mock اجرا می‌شود و Telegram یا GitHub واقعی را صدا نمی‌زند. یازده آزمون آن نمایش وضعیت پیش‌نویس‌ها، ثبت پایدار صف پیش از تأیید update، retry محدود به درخواست‌های خواندنی، و بازیابی امن ارسال را بررسی می‌کنند.

یازده آزمون این فایل موفق‌اند. ledger ارسال، ارسال تأییدشده را از retry بعدی کنار می‌گذارد. رد صریح Telegram خودکار تکرار نمی‌شود. نتیجهٔ مبهم ارسال یا شکست checkpoint به وضعیت `unknown` می‌رود و نیازمند تطبیق دستی است. نتیجهٔ مبهم بارگذاری رسانهٔ پیش‌نمایش نیز قرنطینه می‌شود و خودکار دوباره ارسال نمی‌شود. کل مجموعهٔ آزمون مخزن ۶۸ آزمون موفق دارد.

```bash
python3 -m unittest discover -s tests -p 'test_draft_retry_recovery.py' -v
```

## پیش‌نیازهای اجرا

برای پیاده‌سازی واقعی، Project ID، منطقهٔ مشترک Cloud Tasks و Cloud Run، URL سرویس‌های ingress و worker، service accountها، مجوز deploy و Secretهای دو ربات لازم‌اند. هیچ سرویس Cloud Run، صف، webhook Telegram یا Secret در این مرحله ساخته یا تغییر داده نشده است.

## منابع

[1]: https://core.telegram.org/bots/api "Telegram Bot API"
[2]: https://core.telegram.org/bots/faq "Telegram Bots FAQ"
[3]: https://docs.cloud.google.com/run/docs/triggering/using-tasks "Executing asynchronous tasks with Cloud Run and Cloud Tasks"
[4]: https://docs.cloud.google.com/tasks/docs/dual-overview "Understand Cloud Tasks"
[5]: https://docs.cloud.google.com/pubsub/docs/ordering "Order messages with Pub/Sub"
[6]: https://docs.cloud.google.com/pubsub/docs/dead-letter-topics "Pub/Sub dead-letter topics"
[7]: https://docs.cloud.google.com/run/docs/configuring/min-instances "Set minimum instances for Cloud Run services"
[8]: https://docs.cloud.google.com/tasks/docs/comp-pub-sub "Choose Cloud Tasks or Pub/Sub"
[9]: https://docs.cloud.google.com/tasks/docs/create-tasks "Create Cloud Tasks tasks"
