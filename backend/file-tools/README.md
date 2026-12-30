# file-tools: ابزارهای Excel، Word و PDF برای Hermes

سه سرویس مستقل که هر کدام با MCP به Hermes وصل می‌شوند. به دیتابیس، فایل‌سرور و سرویس‌های DCC وصل نیستند و هیچ متنی را بیرون از سرور نمی‌فرستند.

| سرویس | پورت | ابزارها |
|---|---|---|
| `excel-tools` | 8013 | `excel_read`، `excel_create`، `excel_edit`، `convert_to_excel` |
| `word-tools` | 8014 | `word_read`، `word_create`، `word_edit`، `convert_to_word` |
| `pdf-tools` | 8015 | `pdf_read`، `pdf_edit`، `pdf_merge`، `convert_to_pdf` |

**قانون تبدیل:** سرویسِ نوع *خروجی* تبدیل را انجام می‌دهد. «این ورد را اکسل کن» یعنی `convert_to_excel`. این قانون در توضیح ابزارها هم هست تا Hermes اشتباه نکند.

هر سه از یک image اجرا می‌شوند، چون LibreOffice و OCR مشترک‌اند، ولی کانتینرشان جداست و هر کدام را می‌شود جدا خاموش یا restart کرد.

## فایل چطور جابه‌جا می‌شود
1. کاربر فایل را در چت Open WebUI پیوست می‌کند. فیلتر `openwebui_file_filter.py` آن را به سرویس می‌فرستد و `file_id` را به پیام اضافه می‌کند.
2. Hermes ابزار را با همان `file_id` صدا می‌زند.
3. خروجی همیشه یک فایل جدید است، با `file_id` و `download_url` جدید. فایل اصلی عوض نمی‌شود.

لینک دانلود کلید نمی‌خواهد تا در مرورگر باز شود؛ هر کسی که لینک را داشته باشد می‌تواند فایل را بگیرد. فایل‌ها بعد از `KEEP_DAYS` روز، موقع ذخیرهٔ فایل بعدی، پاک می‌شوند.

## نصب روی سرور
همهٔ دستورها از پوشهٔ `docker-compose.yml` اصلی (مثلاً `~/enterprise-agent-platform`). پوشهٔ `file-tools` را در `backend/` بگذارید.

**۱. سرویس‌ها**
```
cp backend/file-tools/.env.example backend/file-tools/.env
sed -i "s/^API_KEY=.*/API_KEY=$(openssl rand -hex 24)/" backend/file-tools/.env
grep ^API_KEY backend/file-tools/.env

docker compose -f docker-compose.yml -f backend/file-tools/docker-compose.file-tools.yml up -d --build excel-tools word-tools pdf-tools
for p in 8013 8014 8015; do curl -s http://127.0.0.1:$p/health; echo; done
```
اگر IP سرور `192.168.1.185` نیست، `SERVER_IP=...` را در `.env` اصلی (کنار `docker-compose.yml`) بنویسید؛ لینک‌های دانلود با آن ساخته می‌شوند.

**فونت B Nazanin:** این فونت در Debian نیست. قبل از build، فایل‌های `BNAZANIN.TTF` و `BNAZNNBD.TTF` (پررنگ) را از `C:\Windows\Fonts` یک ویندوز در `backend/file-tools/fonts/` بگذارید. بررسی:
```
docker compose -f docker-compose.yml -f backend/file-tools/docker-compose.file-tools.yml exec pdf-tools fc-list | grep -i nazanin
```
بدون آن‌ها PDF با Noto Naskh ساخته می‌شود. فونت، اندازه و فاصلهٔ خطوط با `WORD_...` در `.env` عوض می‌شوند (نمونه در `.env.example`) و بعد از تغییر، `up -d` کافی است. فایل Word روی کامپیوتری که B Nazanin ندارد با فونت دیگری دیده می‌شود.

**۲. Hermes** (با کاربر `hermes`)
```
hermes config set FILE_TOOLS_KEY <همان API_KEY>
grep ^FILE_TOOLS_KEY ~/.hermes/.env      # اگر چیزی نشان نداد، خط FILE_TOOLS_KEY=... را دستی به این فایل اضافه کنید
nano ~/.hermes/config.yaml               # محتوای hermes-config.example.yaml را اضافه کنید
hermes mcp test excel
hermes mcp test word
hermes mcp test pdf                      # هر کدام باید «Tools discovered: 4» بدهد
hermes gateway restart
```

**۳. فیلتر Open WebUI**

در Admin Panel > Functions یک تابع جدید بسازید، محتوای `openwebui_file_filter.py` را در آن بگذارید و روشنش کنید. در Valves آن، `api_key` را همان `API_KEY` بگذارید. بعد فیلتر را Global کنید یا فقط برای مدل Hermes روشن کنید.

`api_url` پیش‌فرض (`http://excel-tools:8013`) وقتی کار می‌کند که Open WebUI در همان compose باشد؛ وگرنه `http://192.168.1.185:8013` را بنویسید.

**۴. تست در چت:** یک فایل Word پیوست کنید و بنویسید «این را اکسل کن».

## محدودیت‌ها
- **متن داخل PDF ویرایش نمی‌شود.** راهش تبدیل به Word، ویرایش و تبدیل دوباره به PDF است. در تبدیل PDF به Word، متن و جدول منتقل می‌شود، نه عکس و چیدمان دقیق.
- **حذف ردیف اکسل** اگر فایل فرمول داشته باشد یا شیت، خانهٔ ادغام‌شده، جدول، فیلتر یا عکس داشته باشد انجام نمی‌شود، چون آدرس‌ها خراب می‌شوند. ابزار دلیل را به Hermes می‌گوید.
- **شکل، کادر متن و Slicer** در اکسل ویرایش‌شده نمی‌مانند (عکس PNG/JPG می‌ماند). ابزار در این حالت هشدار می‌دهد. برای اکسل جامع VPIS از `dcc-vpis` استفاده کنید.
- **فرمول‌های تازه** تا وقتی فایل در Excel باز نشود مقدار ندارند و `excel_read` خود فرمول را نشان می‌دهد.
- **PDF فارسی:** در آزمایش با یک سند فارسی، حدود ۳٪ کلمه‌های خوانده‌شده کمی عوض شدند (مثل «دسرتس» به‌جای «دسترس»)، به‌خاطر حروف چسبیدهٔ فونت. اگر Word سند هست، همان را بدهید.
- **اسکن و عکس** با OCR خوانده می‌شوند و باید با اصل سند مقایسه شوند.
- **PDF خروجی** با فونت‌های داخل کانتینر ساخته می‌شود. فونت‌های دیگری که سندها لازم دارند را هم در `fonts/` بگذارید و دوباره build کنید.

## تست‌ها
```
pip install -e ".[test]"
pytest -q
```
تست‌های تبدیل به LibreOffice و OCR به Tesseract نیاز دارند و بدون آن‌ها رد (skip) می‌شوند.
