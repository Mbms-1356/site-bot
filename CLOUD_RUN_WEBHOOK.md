# Cloud Run Webhook Deployment

این معماری سه سرویس جدا دارد: `forexin-signals` برای `bot.py`، `forexin-site` برای `bot2.py` و `forexin-content` برای `content_agent.py`. هر سرویس یک URL عمومی HTTPS و یک `WEBHOOK_SECRET` جدا دارد. Tokenها فقط در Secret Manager یا Environment Variables سرویس قرار می‌گیرند و هرگز در Git ذخیره نمی‌شوند.

> **وضعیت فعلی:** وبهوکِ `content_webhook.py` برای دریافت محتوای تولیدی هنوز آمادهٔ cutover زنده نیست؛ `process_once()` پردازش فایل را در یک thread پس‌زمینهٔ موقت اجرا می‌کند و endpoint می‌تواند پیش از اتمام آن پاسخ موفق بدهد. پیش از ثبت وبهوک محتوایی باید صف پایدار و بازیابی‌پذیر پیاده شود. این هشدار مانعِ بررسی جداگانهٔ وبهوک دو ربات کاربری نیست.

## Environment variables

### Signals

- `SERVICE=signals`
- `TELEGRAM_BOT_TOKEN`
- `WEBHOOK_SECRET`
- `GH_TOKEN` و `GH_REPO=Mbms-1356/site-bot` در صورت نیاز به ذخیره وضعیت

### Site bot

- `SERVICE=site`
- `TELEGRAM_SITE_BOT_TOKEN`
- `WEBHOOK_SECRET`
- `GH_TOKEN` و `GH_REPO=Mbms-1356/site-bot` در صورت نیاز

### Content agent

- `SERVICE=content`
- `TOKEN_CONTENT_AGENT`
- `WEBHOOK_SECRET`
- `GH_PAT`, `GROQ_KEY`, `OPENROUTER_KEY`
- `GH_STAGING_PAT` — fine-grained token limited to contents read/write on `Mbms-1356/mahdi-`
- `CONTENT_STAGING_REPO=Mbms-1356/mahdi-`
- `CONTENT_PUBLISH_CHANNEL=@forexin_turkaslanifree`
- `CONTENT_ADMIN_CHAT_ID`
- `GITHUB_APP_ID`, `GITHUB_APP_INSTALLATION_ID`, `GITHUB_APP_PRIVATE_KEY`

## Deployment outline

1. Create one Google Cloud project and enable Cloud Run, Artifact Registry, Secret Manager, and Cloud Build.
2. Build this repository image three times with `SERVICE=signals`, `SERVICE=site`, and `SERVICE=content`.
3. Deploy one Cloud Run service per image. Set `min-instances=1` for the two user-facing bots when the free quota and billing configuration permit it; otherwise scale-to-zero can introduce a cold start.
4. Store every token and private key in Secret Manager and mount them as environment variables.
5. For each service, call Telegram `setWebhook` with:

   `https://api.telegram.org/bot<TOKEN>/setWebhook?url=https://<SERVICE_URL>/telegram/<WEBHOOK_SECRET>&secret_token=<WEBHOOK_SECRET>`

6. Verify `/healthz`, then send `/start` and press a button in each bot.
7. Keep GitHub Actions for scheduled content, backups, and recovery until the Webhook services have passed a complete human test.

The repository does not include tokens, project IDs, service URLs, or secret values.
