# DANA Login Reader

خواندن سایت‌های login‌دار از داخل چت Open WebUI، با مدل `hermes-agent` یا مدل‌های دیگر. سرویس روی سرور خودت با یک مرورگر واقعی کار می‌کند و همهٔ کارمندها از یک حساب مشترک استفاده می‌کنند.

```
کارمند در چت لینک صفحه را می‌فرستد
  ├─ session هست ← متن صفحه برمی‌گردد
  └─ session نیست یا تمام شده ← چت یک لینک ورود می‌دهد
        ← یک نفر کپچا را می‌زند ← session برای همه ذخیره می‌شود ← «ادامه بده»
```

رمز فقط در فایل `.env` سرور است و به چت یا مدل نمی‌رسد.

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
3. سایت‌ها را بنویس: `cp -n config/sites.example.yaml config/sites.yaml` و بعد `nano config/sites.yaml`. برای شروع فقط `login_url` و `hosts` لازم است.
4. اجرا کن:
   ```bash
   docker compose up -d --build
   docker compose ps         # باید healthy باشد
   ```

صفحهٔ ورود روی پورت 8020 است. اگر IP سرور `192.168.1.185` نیست، `PUBLIC_URL='http://IP:8020'` را در `.env` بگذار. اگر پورت 8020 پر است، `LOGIN_PORT` را هم عوض کن و همان پورت را در `PUBLIC_URL` و تنظیم Hermes بنویس.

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
docker compose exec reader python3 -m app.cli login-link portal
```

لینک را در مرورگر باز کن و وارد شو. بعد:

```bash
docker compose exec reader python3 -m app.cli check portal https://portal.example.com/orders
```

اگر `OK` و متن خود حساب را دیدی، آماده است. سایت بدون کپچا به لینک ورود نیاز ندارد و همان `check` کافی است.

## ۳. وصل کردن به Hermes (مدل hermes-agent)

با همان کاربری که Hermes را اجرا می‌کند:

```bash
hermes config set LOGIN_READER_KEY <مقدار READER_API_KEY از .env>
nano ~/.hermes/config.yaml          # طبق hermes-config.example.yaml
hermes mcp test login_reader        # باید «Tools discovered: 1» بدهد
hermes gateway restart
```

اگر سایت تازه‌ای به `sites.yaml` اضافه کردی، بعد از بالا آمدن سرویس دوباره `hermes gateway restart` بزن، چون فهرست سایت‌ها در توضیح ابزار است.

## ۴. وصل کردن به مدل‌های دیگر (مثل DeepSeek)

فقط اگر از مدلی غیر از `hermes-agent` استفاده می‌کنی. ابزار Workspace با `hermes-agent` کار نمی‌کند.

1. در **Workspace > Tools > +** نام را `DANA Login Reader` و شناسه را `dana_login_reader` بگذار.
2. کل محتوای `openwebui/dana_login_reader.py` را بگذار و ذخیره کن.
3. در **Valves**، مقدار `READER_API_KEY` را در `API_KEY` بگذار و ابزار را در چت روشن کن.

## ورود با کپچا یا کد پیامکی

ابزار کپچا را حل نمی‌کند؛ آدم می‌زند. وقتی ورود لازم باشد، چت لینک می‌دهد:

1. لینک را باز کن. تصویر زندهٔ مرورگر سرور را می‌بینی.
2. اگر نام کاربری و رمز در `.env` باشد، از قبل پر شده و رمز پوشیده است. فقط کد را در کادر بزرگ بالای تصویر بنویس و **ورود** را بزن. پیام خطای سایت همان بالا نشان داده می‌شود.
3. وقتی حساب را دیدی، **وارد شدم** را بزن. اگر `logged_in_selector` درست باشد، صفحه خودش تمام می‌شود.
4. به چت برگرد و بنویس «ادامه بده».

لینک ۱۵ دقیقه اعتبار دارد و هر کس آن را داشته باشد می‌تواند در آن صفحه کار کند، پس بیرون از شرکت نفرست. اگر دو نفر هم‌زمان درخواست بدهند، هر دو همان یک صفحه را می‌گیرند.

رمز را در `.env` بگذار تا کارمندها لازم نباشد آن را بدانند. صفحهٔ ورود داخل شبکهٔ شرکت با `http` است، پس چیزی که در آن تایپ شود رمزنگاری نمی‌شود.

اگر سایت کد Google Authenticator می‌خواهد، secret آن را در `PORTAL_TOTP_SECRET` بگذار تا ورود خودکار شود.

## رفع مشکل

اگر صفحهٔ ورود سایتی درست کار نکرد، این دستور فرم آن را توصیف می‌کند. وارد حساب نمی‌شود و رمز را نشان نمی‌دهد:

```bash
docker compose exec reader python3 -m app.cli inspect portal
```

| پیام `check` | کار لازم |
|---|---|
| `form_not_found` | در صفحهٔ login، راست‌کلیک > Inspect بزن و `username_selector`، `password_selector` و `submit_selector` را بنویس |
| `login_failed` | رمز و نام کاربری را بررسی کن. اگر درست‌اند، `submit_selector` و `logged_in_selector` را تنظیم کن |
| `login_blocked` | بعد از ۲ ورود ناموفق متوقف می‌شود تا حساب قفل نشود. تنظیمات را درست کن و `docker compose up -d --force-recreate` بزن |
| `login_not_kept` | حساب به آن صفحه دسترسی ندارد، یا `logged_in_selector` درست نیست |
| `login_host_not_allowed` | فرم روی آدرس دیگری است. اگر آن را می‌شناسی، به `login_hosts` اضافه کن |
| `left_site` | آدرس مقصد را، اگر مال همان سایت است، به `hosts` اضافه کن |
| `captcha`، `otp_needed`، `manual_login_needed` | با `login-link` یک بار وارد شو |
| `page_error` | آدرس اشتباه است، یا session تمام شده و باید دوباره وارد شوی |
| لینک ورود باز نمی‌شود | `docker compose ps` را ببین و `PUBLIC_URL` را از یک کامپیوتر دیگر امتحان کن |
| بعد از ورود دوباره لینک می‌دهد | سایت session را نگه نمی‌دارد. خروجی `check` و log را ببین |
| `OK` ولی متن، متن کاربر مهمان است | `logged_in_selector` را بنویس، مثلاً selector دکمهٔ خروج |
| container بالا نمی‌آید و در log کلمهٔ `sandbox` هست | سرور اجازهٔ sandbox مرورگر را نمی‌دهد. اگر فقط سایت‌های مورد اعتماد داری، `BROWSER_SANDBOX=false` را به `.env` اضافه کن |

log: `docker compose logs --tail 50 reader`

## چه کاری می‌کند و نمی‌کند

- فقط آدرس‌های داخل `hosts` را باز می‌کند و رمز را فقط روی `hosts` و `login_hosts` وارد می‌کند.
- هر کارمندی که به Hermes دسترسی دارد، هر چیزی را که این حساب مشترک می‌بیند می‌تواند بخواند.
- ابزار فقط می‌خواند: کلیک نمی‌کند و فرم پر نمی‌کند. ولی کسی که لینک ورود را باز کرده، تا زدن «وارد شدم» می‌تواند در سایت کلیک کند. لینک‌هایی که شبیه خروج یا حذف‌اند باز نمی‌شوند.
- متن صفحه به ارائه‌دهندهٔ مدل فرستاده و در تاریخچهٔ چت ذخیره می‌شود.
- PDF، عکس و canvas را نمی‌خواند.
- session سایت‌ها رمزنگاری‌نشده در volume داکر می‌ماند. حذف: `python3 -m app.cli forget portal` و بعد restart.
- ورود خودکار در بعضی سایت‌ها خلاف قوانین است و ممکن است حساب را ببندند. قوانین سایت را ببین.

## به‌روزرسانی از نسخهٔ ۱.۰

`.env` و `config/sites.yaml` دست نمی‌خورند. فایل zip را به `~/enterprise-agent-platform/backend/` ببر و آنجا بزن:

```bash
python3 -m zipfile -e dana-login-reader-1.1.2.zip .
cd dana-login-reader
docker compose up -d --build
```

پوشهٔ `pc/` و فایل `session.json` دیگر لازم نیستند.
