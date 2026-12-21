# dcc-vpis: به‌روزرسانی اکسل جامع VPIS (پروژه ۹۲۱ اندیمشک)

سرویس مستقل، کنار `platform-api` و `identity-test` و `dcc-filing` در پوشه `backend`.
پوشه‌هایی را که dcc-filing می‌سازد می‌خواند و شیت `VPIS` اکسل جامع (`921- Andimeshk Report.xlsx`) را پر می‌کند.

```
backend/
├── platform-api/
├── identity-test/
├── dcc-filing/
└── dcc-vpis/      ← این سرویس
```

## از کجا می‌خواند
| منبع | چه چیزی |
|---|---|
| `921- Transmittal & Email/AISPC-10-VPIS-DTA_PSM-TR-####/` | از فایل Word ترنسمیتال: شماره، تاریخ، Document No.، Title، Rev.، POI |
| هدر خود مدرک در همان پوشه (PDF، Word یا Excel) | Class، و اگر در ترنسمیتال نبود Title و POI |
| `921- Received/AISPC-10-VPIS-PSM_DTA-TR-####/` | شماره مدرک از نام فایل‌ها، کد (`CODE 3`) از نام فایل یا متن ترنسمیتال PSM |

اگر در پوشه TR فایل Word نباشد، مدارک از نام فایل‌ها (`<DocNo>-<Rev>.pdf`) و تاریخ از زمان گذاشتن PDF برداشته می‌شود.

## چه چیزی در اکسل می‌نویسد
ستون‌ها از روی متن سرستون‌ها پیدا می‌شوند، نه از حرف ستون.

**ارسال ما (DTA_PSM-TR):**
- ردیف مدرک از روی DOCUMENT NO. پیدا می‌شود.
- مدرک جدید در اولین ردیف خالی بعد از آخرین مدرک VP می‌رود (قبل از فهرست TQ). DOCUMENT NO.، TITLE، DISCIPLINE (از شماره مدرک)، Class و P.O.I (PSM) FIRST ISSUE پر می‌شوند.
- در ردیف‌های موجود، TITLE و DISCIPLINE و Class و P.O.I FIRST فقط اگر خالی باشند پر می‌شوند. چیزی که دستی نوشته شده رونویسی نمی‌شود.
- Doc. Rev. برابر ریویژن جدید می‌شود. ریویژن‌های B0، B1 و ... در ستون بدون سرستونِ کنار Doc. Rev. می‌روند.
- DTA~PSM = `PSM` (مدرک دست کارفرماست).
- در اولین رفت‌وبرگشت خالی: DTA. TR = شماره ترنسمیتال، Date = تاریخ شمسی (مثل 14050929).

**پاسخ PSM (PSM_DTA-TR):**
- آخرین رفت‌وبرگشتی که DTA. TR دارد و هنوز PSM-COMMENTS ندارد پر می‌شود: PSM-COMMENTS، Date و ST. (کد).
- ST. اصلی ردیف هم همان کد می‌شود. DTA~PSM = `DTA`، و برای CODE 1 خالی.
- اگر کد پیدا نشود، ST. خالی می‌ماند و در طرح هشدار می‌آید.

**اکسل خالی کارفرما (مثل `921- Andimeshk Report-1405 09 16.xlsx`):** اگر شیت VPIS ستون‌های Doc. Rev.، DTA~PSM، ST. و رفت‌وبرگشت را نداشته باشد، در اولین اجرا این سرستون‌ها بعد از ستون Class اضافه می‌شوند و خطوط جدول هم تا آن‌ها ادامه پیدا می‌کند. هر بار که مدرکی رفت‌وبرگشت بیشتری لازم داشته باشد، یک بلوک پنج‌ستونی دیگر اضافه می‌شود. در این حالت No. هم شماره‌گذاری می‌شود. Print Area فرم دست نمی‌خورد، پس ستون‌های جدید در چاپ نمی‌آیند.

**این ستون‌ها را پر نمی‌کند** (برای مدرک جدید خالی می‌مانند و در طرح فهرست می‌شوند):
مسئول (ستون A)، No.، PLANNED ISSUE DATE (FIRST و FINAL)، P.O.I (PSM) FINAL ISSUE، Weight Factor.

## ایمنی
- اول «طرح» ساخته می‌شود و اکسل دست نمی‌خورد. فقط بعد از تأیید نوشته می‌شود.
- ترنسمیتالی که شماره‌اش جایی در اکسل آمده، دوباره ثبت نمی‌شود. اجرای دوباره ضرری ندارد.
- اگر اکسل در Excel باز باشد (فایل `~$`)، یا بعد از طرح تغییر کرده باشد، اجرا نمی‌شود.
- قبل از نوشتن، یک نسخه از اکسل در `_BACKUP/VPIS/` ذخیره می‌شود.
- فقط XML شیت VPIS عوض می‌شود. لوگوها، شیت‌های Cover و Tabulation، فرمول‌ها و لینک‌ها دست نمی‌خورند. اکسل با openpyxl ذخیره نمی‌شود چون عکس‌ها را پاک می‌کند.
- هر خانه‌ای که عوض شود در `_LOG/vpis-log.csv` ثبت می‌شود (مقدار قبلی و جدید).

## نصب روی سرور 192.168.1.185
1. پوشه `dcc-vpis` را در `backend/` کنار `dcc-filing` بگذار.
2. `.env` را از روی `.env.example` بساز. خطوط SMB را از `dcc-filing/.env` کپی کن.
3. اکسل جامع را در `00-BASICS` بگذار با نام `921- Andimeshk Report.xlsx`، یا مسیرش را در `VPIS_MASTER` بنویس.
4. سرویس را از `docker-compose.dcc-vpis.yml` به compose اضافه کن و بالا بیاور:
   ```
   sudo docker compose up -d --build dcc-vpis
   ```
5. تست:
   ```
   sudo docker compose exec dcc-vpis dcc-vpis check
   sudo docker compose exec dcc-vpis dcc-vpis plan
   sudo docker compose exec -it dcc-vpis dcc-vpis apply <شناسه طرح>
   sudo docker compose exec dcc-vpis dcc-vpis doc AISPC-10-910-VP-DTA-PM-0043-SCH-0001
   ```
   در `check` باید تعداد مدارک و ترنسمیتال‌های ثبت‌شده بیاید.

اگر نمی‌خواهی ترنسمیتال‌های قدیمی که به هر دلیل در اکسل نیستند خوانده شوند، `TR_OUT_FROM=503` بگذار.

## اتصال به Open WebUI
یک سرور OpenAPI دیگر اضافه کن:
- URL: `http://dcc-vpis:8011` (یا `http://192.168.1.185:8011`)
- Auth: Bearer، همان `API_KEY`

ابزارها: `vpis_plan`، `vpis_apply`، `vpis_document`.

متن پیشنهادی برای system prompt ایجنت DCC:
```
بعد از هر filing_apply موفق، یا وقتی کاربر خواست اکسل جامع به‌روز شود:
1) vpis_plan را صدا بزن.
2) متن summary را عیناً نشان بده، از جمله ستون‌هایی که خالی ماندند، و بپرس «تأیید می‌کنی؟».
3) فقط اگر کاربر صریحاً تأیید کرد، vpis_apply را با همان plan_id صدا بزن.
برای پرسش‌هایی مثل «وضعیت SCH-0001» از vpis_document استفاده کن.
هرگز بدون تأیید کاربر vpis_apply را صدا نزن.
```

## تست‌ها
```
pip install -e ".[test]"
pytest -q
```
