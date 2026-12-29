# DANA Login Reader

ابزاری شبیه Jina برای سایت‌های login‌دار. در چت فقط لینک را می‌دهی؛ سرویس روی سرور خودت با یک مرورگر واقعی وارد سایت می‌شود، صفحه را می‌خواند و متن را برمی‌گرداند.

```
مدل ← ابزار Open WebUI ← سرویس dana-login-reader روی سرور تو ← سایت
```

رمز فقط در فایل `.env` سرور است. به چت، مدل یا Open WebUI نمی‌رسد.

## ۱. نصب روی سرور

به Docker Compose نسخهٔ ۲ نیاز دارد. حجم image حدود چند گیگابایت است.

1. پوشهٔ `dana-login-reader` را روی سرور بگذار و واردش شو.
2. فایل رمزها را بساز:
   ```bash
   cp .env.example .env
   chmod 600 .env
   openssl rand -hex 32      # خروجی را جلوی READER_API_KEY بگذار
   nano .env
   ```
3. سایت‌ها را در `config/sites.yaml` بنویس. برای شروع فقط `login_url` و `hosts` لازم است.
4. اجرا کن:
   ```bash
   docker compose up -d --build
   docker compose ps         # باید healthy باشد
   ```

اگر خطای `network enterprise-agent-platform_default not found` دیدی، نام شبکهٔ Open WebUI را با `docker network ls` پیدا کن و در آخر `docker-compose.yml` بگذار.

### نام سایت و رمزش

نام سایت در `sites.yaml` با حروف بزرگ، اول نام متغیرها می‌آید و `-` به `_` تبدیل می‌شود:

| `sites.yaml` | `.env` |
|---|---|
| `portal` | `PORTAL_USERNAME`، `PORTAL_PASSWORD` |
| `my-shop` | `MY_SHOP_USERNAME`، `MY_SHOP_PASSWORD` |

رمز را داخل `' '` بگذار تا `$` و `#` خراب نشوند.

## ۲. امتحان هر سایت، قبل از چت

```bash
docker compose exec reader python3 -m app.cli check portal https://portal.example.com/orders
```

اگر `OK` و متن درست صفحه را دیدی، آماده است. اگر `FAILED` دیدی، جدول «رفع مشکل» را ببین.

## ۳. اضافه کردن به Open WebUI

1. **Workspace > Tools > +** را باز کن.
2. نام را `DANA Login Reader` و شناسه را `dana_login_reader` بگذار.
3. کل محتوای `openwebui/dana_login_reader.py` را جای کد پیش‌فرض بگذار و ذخیره کن.
4. **Valves** ابزار را باز کن و مقدار `READER_API_KEY` را در `API_KEY` بگذار.
5. در چت، مدل را انتخاب و ابزار را روشن کن. مثال: «https://portal.example.com/orders را بخوان و سفارش‌ها را در جدول بده.»

**ابزار را private نگه دار.** هر کس به آن دسترسی داشته باشد، صفحه‌ها را با حساب تو می‌خواند.

## ورود دستی (سایت با کپچا یا کد پیامکی)

ابزار کپچا را دور نمی‌زند. یک بار خودت وارد می‌شوی و سرویس تا تمام شدن session از آن استفاده می‌کند.

1. در `sites.yaml` برای آن سایت `manual_login: true` بگذار و `docker compose up -d --force-recreate` را بزن.
2. روی کامپیوتر خودت (Python و Chrome لازم است):
   ```bash
   pip install playwright==1.66.1
   python pc/manual_login.py portal https://portal.example.com/login
   ```
   در پنجرهٔ بازشده وارد شو، بعد در ترمینال Enter بزن. فایل `portal.session.json` ساخته می‌شود.
3. فایل را به سرور ببر و وارد کن:
   ```bash
   docker compose exec -T reader python3 -m app.cli import-session portal < portal.session.json
   ```
4. فایل را از هر دو جا پاک کن. این فایل مثل رمز است.

بعضی سایت‌ها session را به IP یا مرورگر وصل می‌کنند. برای آن‌ها این روش کار نمی‌کند و extension قبلی (DANA Tab Reader) مناسب است.

اگر سایت کد Google Authenticator می‌خواهد، ورود دستی لازم نیست: secret آن را در `PORTAL_TOTP_SECRET` بگذار.

## رفع مشکل

| پیام `check` | کار لازم |
|---|---|
| `form_not_found` | در صفحهٔ login، راست‌کلیک > Inspect بزن و `username_selector`، `password_selector` و `submit_selector` را بنویس |
| `login_failed` | رمز و نام کاربری را بررسی کن. اگر درست‌اند، `submit_selector` و `logged_in_selector` را تنظیم کن |
| `login_blocked` | بعد از ۲ ورود ناموفق متوقف می‌شود تا حساب قفل نشود. تنظیمات را درست کن و `docker compose up -d --force-recreate` بزن |
| `login_not_kept` | حساب به آن صفحه دسترسی ندارد، یا `logged_in_selector` درست نیست |
| `login_host_not_allowed` | فرم روی آدرس دیگری است. اگر آن را می‌شناسی، به `login_hosts` اضافه کن |
| `left_site` | آدرس مقصد را، اگر مال همان سایت است، به `hosts` اضافه کن |
| `captcha`، `otp_needed` | بخش «ورود دستی» |
| `OK` ولی متن، متن کاربر مهمان است | `logged_in_selector` را بنویس، مثلاً selector دکمهٔ خروج |
| container بالا نمی‌آید و در log کلمهٔ `sandbox` هست | سرور اجازهٔ sandbox مرورگر را نمی‌دهد. اگر فقط سایت‌های مورد اعتماد داری، `BROWSER_SANDBOX=false` را به `.env` اضافه کن |

log: `docker compose logs --tail 50 reader`

## چه کاری می‌کند و نمی‌کند

- فقط آدرس‌های داخل `hosts` را باز می‌کند و رمز را فقط روی `hosts` و `login_hosts` وارد می‌کند.
- بعد از ورود فقط می‌خواند: کلیک نمی‌کند و فرم پر نمی‌کند. لینک‌هایی که شبیه خروج یا حذف‌اند باز نمی‌شوند.
- متن صفحه به ارائه‌دهندهٔ مدل فرستاده و در تاریخچهٔ چت ذخیره می‌شود.
- PDF، عکس و canvas را نمی‌خواند.
- session سایت‌ها رمزنگاری‌نشده در volume داکر می‌ماند. حذف: `python3 -m app.cli forget portal` و بعد restart.
- ورود خودکار در بعضی سایت‌ها خلاف قوانین است و ممکن است حساب را ببندند. قوانین سایت را ببین.
