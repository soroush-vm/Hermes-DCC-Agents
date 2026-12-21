# dcc-filing: ابزار پوشه‌بندی خودکار (پروژه ۹۲۱ اندیمشک)

این ابزار فایل‌های داخل `OURS-INPUTS` و `VENDOR-INPUTS` را می‌خواند و آن‌ها را در پوشه‌های درست جابه‌جا می‌کند.
مستقیم با فایل‌شر شرکت کار می‌کند (پروتکل SMB) و نیازی به mount کردن پوشه روی سرور نیست.

```
smb://192.168.1.2/pskda-1/PUBLIC FOLDERS/New/Test Agent DCC
├── 00-BASICS
├── OURS-INPUTS          ← فایل‌های ارسالی ما برای اولین بار
├── VENDOR-INPUTS        ← فایل‌های دریافتی از PSM
├── 921- Transmittal & Email
│   └── AISPC-10-VPIS-DTA_PSM-TR-0503
│       ├── ...-DBA-0123-A0.pdf
│       ├── ...-DBA-0123-A0.docx
│       └── AISPC-10-VPIS-DTA_PSM-TR-0503.docx   ← ساخته‌شده از قالب
├── 921- Received
│   └── AISPC-10-VPIS-PSM_DTA-TR-0005   (نام فایل‌ها دست نمی‌خورد)
└── _LOG/filing-log.csv
```

## قانون نام‌گذاری OURS-INPUTS
- `<شماره مدرک>-<ریویژن>.<پسوند>` مثل `AISPC-10-910-VP-DTA-PR-0043-DBA-0123-A0.pdf`
- پاسخ ما: `<شماره مدرک>-<ریویژن>-Reply.<پسوند>`
- هر «شماره مدرک + ریویژن» یک ترنسمیتال جدید می‌گیرد و حداقل یک PDF لازم دارد.
- شماره ترنسمیتال = بزرگ‌ترین شماره موجود + ۱ (یا `TR_START` اگر بزرگ‌تر باشد).
- اگر همان مدرک و ریویژن قبلاً ارسال شده باشد، جابه‌جا نمی‌شود.

## مشخصات از خود مدرک
از صفحهٔ اول PDF (اگر نشد، از هدر فایل Word یا Cover فایل اکسل) خوانده می‌شود:
شماره مدرک و ریویژن، Document Title، تعداد صفحه (Page 1 of N)، Class، Purpose of Issue، اندازه کاغذ.
- اگر شماره یا ریویژن داخل مدرک با نام فایل فرق کند، آن مدرک جابه‌جا نمی‌شود.
- POI از Purpose of Issue همان ریویژن گرفته می‌شود (ISSUED FOR APPROVAL → IFA، ISSUE FOR REVIEW → IFR و ...).
- به‌روزرسانی VPIS در این ابزار نیست و سرویس جداگانه‌ای خواهد بود.

## فایل ترنسمیتال
- قالب: `00-BASICS/AISPC-10-VPIS-DTA_PSM-TR-0000.docx`
- فقط Transmittal No. و Transmittal Date و جدول مدرک عوض می‌شوند. بخش Sender/Receiver و پایین صفحه دست نمی‌خورد.
- تاریخ ترنسمیتال = زمانی که PDF در پوشهٔ ورودی گذاشته شده (به وقت تهران).
- رنگ زرد خانه‌های پرشده برداشته می‌شود.
- اگر `sender_logo.png` و `project_logo.png` در 00-BASICS باشند، جای `${sender_log}` و `${project_logo}` گذاشته می‌شوند.

## قانون VENDOR-INPUTS
- هر بسته در یک پوشه که نامش شماره ترنسمیتال PSM را دارد (`AISPC-10-VPIS-PSM_DTA-TR-0005`)، یا
- فایل‌های تکی، به شرط اینکه دقیقاً یکی از آن‌ها نام ترنسمیتال PSM را داشته باشد.

## ایمنی
- اول «طرح» ساخته می‌شود و هیچ فایلی تکان نمی‌خورد. فقط بعد از تأیید اجرا می‌شود.
- هیچ فایلی پاک یا رونویسی نمی‌شود. اگر هم‌نام باشد، با پسوند تاریخ و ساعت ذخیره می‌شود.
- اگر بین طرح و اجرا فایلی عوض شود، اجرا انجام نمی‌شود.
- ابزار فقط داخل `Test Agent DCC` کار می‌کند.
- هر جابه‌جایی در `_LOG/filing-log.csv` ثبت می‌شود.

## نصب روی سرور 192.168.1.185
1. از IT یک کاربر شبکه بگیر (مثلاً `dcc-agent`) که فقط روی `Test Agent DCC` دسترسی خواندن و نوشتن دارد.
2. مطمئن شو سرور 185 به پورت 445 روی 192.168.1.2 دسترسی دارد:
   `nc -zv 192.168.1.2 445`
3. پوشه `dcc-filing` را کنار `docker-compose.yml` کپی کن و فایل `.env` را از روی `.env.example` بساز و رمز را بنویس.
4. سرویس را از `docker-compose.dcc-filing.yml` به compose اضافه کن و بالا بیاور:
   ```
   docker compose up -d --build dcc-filing
   ```
5. تست اتصال:
   ```
   docker compose exec dcc-filing dcc-filing check
   ```
   باید جلوی پوشه‌ها `OK` بیاید.
6. تست دستی بدون Open WebUI:
   ```
   docker compose exec dcc-filing dcc-filing plan ours
   docker compose exec -it dcc-filing dcc-filing apply <شناسه طرح>
   ```

## اتصال به Open WebUI
در Admin Panel > Settings > Tools (یا External Tools) یک سرور OpenAPI اضافه کن:
- URL: `http://dcc-filing:8010` (اگر در یک شبکه docker نیستند: `http://192.168.1.185:8010`)
- Auth: Bearer، همان `API_KEY` فایل `.env`

ابزارها: `inputs_list`، `filing_plan`، `filing_apply`.

متن پیشنهادی برای system prompt ایجنت DCC:
```
وقتی کاربر خواست فایل‌های OURS-INPUTS یا VENDOR-INPUTS بایگانی شوند:
1) filing_plan را با source مناسب صدا بزن.
2) متن summary را عیناً به کاربر نشان بده و بپرس «تأیید می‌کنی؟».
3) فقط اگر کاربر صریحاً تأیید کرد، filing_apply را با همان plan_id صدا بزن و summary نتیجه را نشان بده.
هرگز بدون تأیید کاربر filing_apply را صدا نزن.
```
اگر می‌خواهی نام کاربر در لاگ ثبت شود، در Open WebUI متغیر `ENABLE_FORWARD_USER_INFO_HEADERS=true` را روشن کن.

## تست‌ها
```
pip install -e ".[test]"
pytest -q
```
تست‌ها روی یک پوشه محلی اجرا می‌شوند و به فایل‌شر وصل نمی‌شوند.
