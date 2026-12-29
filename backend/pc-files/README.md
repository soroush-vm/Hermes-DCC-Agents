# pc-files: خواندن فایل از کامپیوتر خود کاربر

کاربر به‌جای آپلود، در چت می‌نویسد: «فایل `D:\Projects\report.docx` را اکسل کن». فایل از کامپیوتر خودش خوانده می‌شود و بقیهٔ کار را همان ابزارهای file-tools انجام می‌دهند.

## چه چیزهایی اینجاست

| فایل | کجا اجرا می‌شود | کارش |
|---|---|---|
| `pc-app/dana_pc.py` | کامپیوتر هر کاربر | برنامهٔ DanaPC: فقط از پوشه‌های مجاز می‌خواند |
| `pc_bridge.py` | سرور، پورت 8016 | درخواست هر کاربر را به کامپیوتر خودش می‌رساند |
| `hermes-plugin/pc-files/` | داخل Hermes | چهار ابزار `pc_connect`، `pc_list`، `pc_get_file` و `pc_see_image` |
| `identity-test/main.py` | سرور | همان فایل فعلی شما با چند خط اضافه: شناسهٔ کاربر را به Hermes می‌دهد |

## مسیر یک درخواست

1. Open WebUI پیام را با توکن امضاشدهٔ کاربر به identity-test می‌فرستد.
2. identity-test توکن را بررسی می‌کند و شناسهٔ کاربر را در `metadata.owui_user` داخل بدنهٔ درخواست به Hermes می‌دهد (برای Hermes 0.19 و قدیمی‌تر، در هدر `X-Hermes-Session-Key`).
3. Hermes ابزار `pc_get_file` را صدا می‌زند. ابزار، کاربر را از همان درخواست می‌شناسد، نه از مدل. پس مدل نمی‌تواند کامپیوتر کس دیگری را بخواهد.
4. pc-bridge کار را به DanaPC همان کاربر می‌دهد. DanaPC خودش به سرور وصل شده است، پس هیچ پورتی روی کامپیوتر باز نیست.
5. DanaPC مسیر را بررسی می‌کند و فایل را می‌فرستد. pc-bridge آن را در file-tools می‌گذارد و `file_id` به چت برمی‌گردد.

**چرا plugin و نه MCP؟** Hermes به سرورهای MCP برای همهٔ کاربرها یک هدر ثابت می‌فرستد، پس MCP نمی‌فهمد چه کسی پشت چت است.

## تصویرها

- نام png، jpg، jpeg، jfif، gif، bmp، tif، tiff، webp، heic، heif، avif و svg در فهرست و جست‌وجو می‌آید.
- `pc_see_image` عکس را به مدل Hermes نشان می‌دهد و جواب مدل به چت برمی‌گردد. عکس تا ۲۰۴۸ پیکسل کوچک می‌شود و از فایل چندصفحه‌ای فقط صفحهٔ اول دیده می‌شود. محتوای svg خوانده نمی‌شود.
- مدل Hermes باید ورودی تصویر داشته باشد، وگرنه ابزار پیام خطای مدل را برمی‌گرداند.
- `pc_get_file` تصویری را که file-tools نمی‌شناسد به png تبدیل و ذخیره می‌کند تا ابزار PDF متن آن را با OCR بخواند.

## نصب روی سرور

پیش‌نیاز: file-tools نصب باشد. پوشهٔ `pc-files` را در `backend/` بگذارید. همهٔ دستورها از پوشهٔ `docker-compose.yml` اصلی (`~/enterprise-agent-platform`).

**۱. pc-bridge**
```
cp backend/pc-files/.env.example backend/pc-files/.env
sed -i "s/^API_KEY=.*/API_KEY=$(openssl rand -hex 24)/" backend/pc-files/.env
FT=$(grep ^API_KEY= backend/file-tools/.env | cut -d= -f2)
sed -i "s/^FILE_TOOLS_KEY=.*/FILE_TOOLS_KEY=$FT/" backend/pc-files/.env

sudo docker compose -f docker-compose.yml -f docker-compose.override.yml -f backend/file-tools/docker-compose.file-tools.yml -f backend/pc-files/docker-compose.pc-files.yml up -d --build pc-bridge
curl -s http://127.0.0.1:8016/health      # {"ok":true}
```

**۲. identity-test**
```
cp backend/identity-test/main.py ~/identity-test-main.py.bak
cp backend/pc-files/identity-test/main.py backend/identity-test/main.py
sudo docker compose up -d --build identity-test
```
در Open WebUI، بخش Admin Settings > Connections، آدرس مدل Hermes باید `http://identity-test:8000/v1` باشد.

بعد در Admin Settings > Models > hermes-agent > Advanced Params مقدار Function Calling را روی **Legacy** بگذارید. مقدار Default کافی نیست: Open WebUI ممکن است نتیجهٔ ابزارهای داخلی خودش را بعد از پیام کاربر اضافه کند و Hermes خطای `No user message found in messages` بدهد.

نسخه‌های Hermes بین ۸ سپتامبر و ۱۱ اکتبر ۲۰۲۶ شناسهٔ کاربر را به ابزارها نمی‌رسانند؛ اگر نسخهٔ شما از این بازه است `hermes update` بزنید.

**۳. Hermes** (با همان کاربری که Hermes را اجرا می‌کند)
```
mkdir -p ~/.hermes/plugins
cp -r backend/pc-files/hermes-plugin/pc-files ~/.hermes/plugins/
printf '\nPC_BRIDGE_KEY=%s\n' "$(grep ^API_KEY= backend/pc-files/.env | cut -d= -f2)" >> ~/.hermes/.env
nano ~/.hermes/config.yaml                # طبق hermes-config.example.yaml
hermes plugins list                       # pc-files باید enabled باشد
hermes gateway restart
```

## نصب روی کامپیوتر کاربر

**ویندوز:** `DanaPC.exe` را در یک پوشهٔ ثابت بگذارید (نه Downloads) و باز کنید. دسترسی Admin نمی‌خواهد.
چون برنامه امضای دیجیتال ندارد، ویندوز بار اول هشدار می‌دهد (More info > Run anyway) و ممکن است آنتی‌ویروس هم اجازه بخواهد. اگر می‌خواهید exe را خودتان بسازید، روی یک ویندوز که Python دارد `pc-app\build.bat` را اجرا کنید.

**اوبونتو:**
```
sudo apt install python3-tk
python3 dana_pc.py
```

**بعد، روی هر دو:**
1. در چت بنویسید «کامپیوترم را وصل کن» و کد را بگیرید (۱۰ دقیقه اعتبار دارد و یک‌بارمصرف است).
2. کد را در DanaPC وارد کنید و Connect را بزنید.
3. با Add folder پوشه‌های مجاز را اضافه کنید و پنجره را ببندید.

از این به بعد با روشن شدن کامپیوتر خودش بالا می‌آید. برای تغییر پوشه‌ها یا قطع اتصال، دوباره بازش کنید. اگر آدرس سرور `192.168.1.185` نیست، در همان پنجره عوضش کنید؛ برای پیش‌فرض دائمی، خط `SERVER` بالای `dana_pc.py` را عوض کنید و exe را دوباره بسازید.

## امنیت

- DanaPC فقط می‌خواند و فقط از پوشه‌های مجاز. `..`، میان‌بر به بیرون پوشه و مسیرهای شبکه‌ای بیرون از پوشه‌های مجاز رد می‌شوند. این بررسی روی خود کامپیوتر است، نه روی سرور.
- فقط سندها (xlsx، xlsm، xls، csv، docx، doc، txt، md، pdf) و تصویرها خوانده یا فهرست می‌شوند، تا ۵۰ مگابایت.
- فهرست هر فایلی که فرستاده شده در `history.log` روی خود کامپیوتر می‌ماند: `%APPDATA%\DanaPC` یا `~/.config/danapc`.
- هر کاربر یک کامپیوتر دارد؛ وصل کردن کامپیوتر جدید، قبلی را قطع می‌کند.
- ارتباط مثل بقیهٔ سیستم `http` و برای شبکهٔ داخلی است. از بیرون شرکت، HTTPS یا VPN لازم است.
- متنی که از فایل خوانده می‌شود به مدل زبانی Hermes می‌رسد. پس فقط پوشه‌های کاری را مجاز کنید.
- نسخهٔ فایل روی سرور مثل فایل‌های دیگر file-tools بعد از `KEEP_DAYS` روز پاک می‌شود.

## اگر کار نکرد

| پیام در چت | راه |
|---|---|
| هویت کاربر به Hermes نرسیده است | مرحلهٔ ۲ نصب (identity-test جدید و آدرس Connections) و کپی دوبارهٔ plugin در مرحلهٔ ۳؛ بعد `hermes gateway restart` |
| No user message found in messages | Function Calling مدل hermes-agent در Open WebUI روی Legacy باشد (مرحلهٔ ۲ نصب) |
| هنوز کامپیوتری وصل نشده است | کاربر باید کد بگیرد و در DanaPC وارد کند |
| کامپیوتر آنلاین نیست | کامپیوتر روشن باشد؛ یک بار DanaPC را باز کنید و وضعیتش را ببینید |
| مدل Hermes این تصویر را نپذیرفت | مدل Hermes ورودی تصویر ندارد یا سرویس‌دهنده‌اش آن را نمی‌پذیرد؛ مدل دیگری برای Hermes بگذارید |
| داخل پوشه‌های مجاز نیست | در DanaPC پوشه را اضافه کنید |
| کلید دسترسی درست نیست | مقدار `PC_BRIDGE_KEY` با `API_KEY` در `backend/pc-files/.env` یکی نیست |

لاگ سرویس: `sudo docker logs $(sudo docker ps -qf name=pc-bridge) --tail 50`

## تست
```
pip install -r requirements.txt pytest python-multipart
pytest -q
```
