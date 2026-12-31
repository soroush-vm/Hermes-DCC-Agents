"""The login page: a person signs in, in the server's own browser, from any computer.

The page shows pictures of the server's browser and passes clicks and keys on. The captcha and SMS
code are entered by the person. The password is filled in from .env when it is there, and hidden.
"""

import asyncio
import base64
import logging
import re
import secrets
import time
from urllib.parse import urlsplit

from playwright.async_api import Error, Page
from playwright.async_api import TimeoutError as PWTimeout

from .browser import OTP, PASSWORD, USERNAME, Reader, Session, _error_page, check_page
from .config import Site

log = logging.getLogger("uvicorn.error")

LINK_SECONDS = 15 * 60
IDLE_SECONDS = 4 * 60  # without anyone looking at the page
VIEW = {"width": 1440, "height": 900}  # narrower pages squeeze some login forms
KEYS = {
    "Enter", "Tab", "Shift+Tab", "Backspace", "Delete", "Escape", "Home", "End",
    "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Control+A",
}  # fmt: skip
HIDDEN = "[data-dana-hidden]"
CODE = "[data-dana-code]:visible"
CODE_IMAGE = "[data-dana-code-image]:visible"
# Many sites draw 5 and ۵ alike but accept only 5.
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "0123456789" * 2)

# Marks the security code field of the login form, not the one of a sign-up form on the same page,
# and the picture next to it.
_MARK_CODE = """(password) => {
  const seen = (el) => { const b = el.getBoundingClientRect(); return b.width > 4 && b.height > 4; };
  const picture = (el) => {
    const b = el.getBoundingClientRect();
    return b.width >= 40 && b.width <= 500 && b.height >= 15 && b.height <= 200;
  };
  const near = (el, levels) => {
    for (let box = el.parentElement, i = 0; box && i < levels; box = box.parentElement, i++) {
      const found = [...box.querySelectorAll('img, canvas, svg')].find(picture);
      if (found) return found;
    }
  };
  const inputs = (area) => [...area.querySelectorAll('input')].filter(
    (el) => /^(text|tel|number|search)$/.test(el.type) && seen(el));
  const says = (el) => [el.name, el.id, el.className, el.placeholder, el.title, el.getAttribute('aria-label'),
    el.getAttribute('formcontrolname'), ...[...(el.labels || [])].map((label) => label.innerText)].join(' ');
  const named = /captcha|security-?_?code|کپچا|(کد|عبارت|متن|حروف|ارقام)\\s*(امنیتی|تصویر|داخل تصویر)|تصویر امنیتی/i;
  let area = password.parentElement, field = null;
  for (; area && !field; area = area.parentElement) field = inputs(area).find((el) => named.test(says(el)));
  // No telling name: a text field after the password, in the same form, with a picture beside it.
  if (!field && password.form) {
    field = inputs(password.form).find(
      (el) => password.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING && near(el, 3));
  }
  if (!field) return false;
  field.setAttribute('data-dana-code', '');
  const image = near(field, 5);
  if (image) image.setAttribute('data-dana-code-image', '');
  return true;
}"""

# The login button: the first one with a login text after the code field, or else the first with any text.
_CLICK_LOGIN = """(field) => {
  const area = field.form || document;
  const buttons = [...area.querySelectorAll('button, input[type=submit], input[type=button], a[role=button]')].filter((el) => {
    const b = el.getBoundingClientRect();
    return b.width > 4 && b.height > 4 && (el.innerText || el.value || '').trim()
      && field.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING;
  });
  const login = buttons.find((el) => /ورود|تایید|تأیید|ادامه|log ?in|sign ?in|submit|verify/i.test(el.innerText || el.value));
  const button = login || buttons.find((el) => el.type === 'submit');
  if (button) button.click();
  return Boolean(button);
}"""


class Login:
    def __init__(self, session: Session):
        self.token = secrets.token_urlsafe(18)
        self.session = session
        self.created = self.seen = time.monotonic()
        self.lock = asyncio.Lock()
        self.page: Page | None = None
        self.state = "new"  # new, open, done, closed
        self.message = ""
        self.filled = False

    @property
    def expired(self) -> bool:
        now = time.monotonic()
        idle = self.state == "open" and now - self.seen > IDLE_SECONDS
        return idle or now - self.created > LINK_SECONDS


class LoginDesk:
    def __init__(self, reader: Reader):
        self.reader = reader
        self.logins: dict[str, Login] = {}

    def link_token(self, site: Site) -> str:
        """The token of the site's login page. People who ask at the same time share one page."""
        session = self.reader.sessions[site.name]
        for login in self.logins.values():
            fresh = time.monotonic() - login.created < LINK_SECONDS / 2 or login.state == "open"
            if login.session is session and login.state in ("new", "open") and not login.expired and fresh:
                return login.token
        login = Login(session)
        self.logins[login.token] = login
        return login.token

    async def tidy(self) -> None:
        """Runs all the time and closes login pages that were left open."""
        while True:
            await asyncio.sleep(15)
            for login in [item for item in self.logins.values() if item.expired]:
                async with login.lock:
                    await self._close(login, "closed")
                self.logins.pop(login.token, None)

    async def look(self, token: str) -> dict:
        login = self.logins.get(token)
        if login is None or login.expired:
            return {"state": "closed"}
        login.seen = time.monotonic()
        async with login.lock:
            if login.state == "new":
                await self._start(login)
            if login.state != "open":
                return {"state": login.state, "message": login.message}
            try:
                if await self._recognised(login):
                    await self._finish(login)
                    return {"state": login.state}
                return await self._picture(login)
            except Error:
                # The page was changing. The next look, a moment later, gets it.
                if login.page and login.page.is_closed():
                    await self._close(login, "closed")
                    return {"state": "closed"}
                return {"state": "open"}

    async def act(self, token: str, events: list[dict]) -> None:
        login = self.logins.get(token)
        if login is None or login.expired:
            return
        async with login.lock:
            page = login.page
            if login.state != "open" or page is None or not self._in_place(login):
                return
            login.message = ""
            for event in events:
                try:
                    if event["type"] == "click":
                        await page.mouse.click(event["x"] * VIEW["width"], event["y"] * VIEW["height"])
                    elif event["type"] == "wheel":
                        await page.mouse.wheel(0, event["y"])
                    elif event["type"] == "text":
                        await page.keyboard.type(event["text"].translate(DIGITS))
                    elif event["type"] == "key" and event["text"] in KEYS:
                        await page.keyboard.press(event["text"])
                except Error:
                    return

    async def send_code(self, token: str, code: str) -> None:
        """Puts the code that the person read into the site's own field and presses the login button."""
        login = self.logins.get(token)
        if login is None or login.expired:
            return
        async with login.lock:
            if login.state != "open" or not self._in_place(login):
                return
            login.message = ""
            page, site = login.page, login.session.site
            try:
                await self._prepare(login)
                field = await self._code_field(login)
                if field is None:
                    login.message = "جای کد در صفحه پیدا نشد. در خود تصویر بنویس."
                    return
                await field.fill("")
                await field.press_sequentially(re.sub(r"\s", "", code).translate(DIGITS), delay=20)
                if site.submit_selector and await page.locator(site.submit_selector).count():
                    await page.locator(site.submit_selector).first.click()
                elif not await field.evaluate(_CLICK_LOGIN):
                    await field.press("Enter")
                await page.wait_for_timeout(1500)
                shown = await self.reader._page_message(page, site)
                if shown:
                    login.message = f"پیام سایت: {shown}"
                    log.info("%s: after the code, the site says: %s", site.name, shown)
            except Error:
                pass  # The page moved on, which is what a sign-in does.

    async def reload(self, token: str) -> None:
        login = self.logins.get(token)
        if login and not login.expired:
            async with login.lock:
                if login.state == "open":
                    # An old guest session can make the site refuse a correct code.
                    await login.page.context.clear_cookies()
                    await self._open_form(login)

    async def confirm(self, token: str) -> dict:
        """The person says that they are signed in."""
        login = self.logins.get(token)
        if login is None or login.expired:
            return {"state": "closed"}
        async with login.lock:
            if login.state == "open":
                try:
                    if not self._in_place(login):
                        login.message = "این صفحه جزو آدرس‌های تعریف‌شدهٔ سایت نیست."
                    elif check_page(login.page.url):
                        login.message = "سایت هنوز کد امنیتی می‌خواهد. اول کد را ثبت کن."
                    elif await login.page.locator(login.session.site.password_selector or PASSWORD).count():
                        login.message = "هنوز فرم ورود دیده می‌شود. اول وارد شو."
                    else:
                        await self._finish(login)
                except Error:
                    login.message = "صفحه در حال تغییر بود. دوباره بزن."
            return {"state": login.state, "message": login.message}

    # ---------- steps, with login.lock held ----------

    async def _start(self, login: Login) -> None:
        session = login.session
        async with session.lock:  # A read that is running finishes first.
            session.person_signing_in = True
            try:
                context = await self.reader.context(session)
                login.page = await context.new_page()
                await login.page.set_viewport_size(VIEW)
            except Exception:
                session.person_signing_in = False
                raise
        self._follow(login, login.page)
        login.state = "open"
        await self._open_form(login)

    def _follow(self, login: Login, page: Page) -> None:
        async def on_dialog(dialog):
            login.message = dialog.message[:300]
            await dialog.accept()

        async def on_popup(popup: Page):
            login.page = popup  # Some sites sign in, in a new window.
            self._follow(login, popup)
            await popup.set_viewport_size(VIEW)

        def on_close(_):
            if login.page is page and login.state == "open":
                others = [p for p in page.context.pages if not p.is_closed()]
                login.page = others[-1] if others else page

        page.on("dialog", on_dialog)
        page.on("popup", on_popup)
        page.on("close", on_close)

    async def _open_form(self, login: Login) -> None:
        page, site = login.page, login.session.site
        login.message = ""
        try:
            url = login.session.check_url or site.login_url
            status = await self.reader._open(page, url)
            if check_page(page.url):
                login.message = "سایت کد امنیتی می‌خواهد. کد را در خود تصویر بنویس و ثبت کن."
                return
            if error := _error_page(page, url, status):
                login.message = f"سایت صفحهٔ ورود را باز نکرد ({error})."
                return
            try:
                await page.locator(login.session.site.password_selector or PASSWORD).first.wait_for(
                    state="visible", timeout=8_000
                )
            except PWTimeout:
                pass  # The person sees what the site shows instead.
            await self._prepare(login)
        except PWTimeout:
            login.message = "سایت دیر جواب می‌دهد. «شروع دوباره» را بزن."
        except Error as exc:
            login.message = f"سایت باز نشد ({self.reader._explain(exc).detail or 'error'})."

    async def _prepare(self, login: Login) -> None:
        """Fills in the shared username and password and finds the code field.

        It runs again on every new form, because a site empties the password after a wrong code.
        """
        page, site = login.page, login.session.site
        if not self._in_place(login):
            return
        password = page.locator(site.password_selector or PASSWORD).first
        has_password = await password.count() > 0
        shared = bool(site.username and site.password)
        if shared and not has_password and site.login_url.split("#")[0] == page.url.split("#")[0]:
            username = page.locator(site.username_selector or USERNAME).first  # The password comes on the next screen.
            if await username.count() and not await username.get_attribute("data-dana-filled"):
                await username.fill(site.username)
                await username.evaluate("(field) => field.setAttribute('data-dana-filled', '1')")
        if not has_password or await password.get_attribute("data-dana-seen"):
            return
        await password.evaluate("(field) => field.setAttribute('data-dana-seen', '1')")
        if shared:
            username = await self.reader._username_field(page, site)
            if username is not None:
                await username.fill(site.username)
            await password.evaluate("(field) => field.setAttribute('data-dana-hidden', '')")
            await password.fill(site.password)
            login.filled = True
        if await password.evaluate(_MARK_CODE) and shared:
            await page.locator(CODE).first.focus()

    @staticmethod
    async def _code_field(login: Login):
        for selector in (CODE, login.session.site.otp_selector or OTP):
            field = login.page.locator(selector).first
            if await field.count():
                return field
        return None

    @staticmethod
    async def _code_picture(login: Login) -> str | None:
        """The security code picture alone, so that the person sees it large."""
        picture = login.page.locator(CODE_IMAGE).first
        box = await picture.bounding_box() if await picture.count() else None
        if not box or box["x"] < 0 or box["y"] < 0:
            return None
        if box["x"] + box["width"] > VIEW["width"] or box["y"] + box["height"] > VIEW["height"]:
            return None
        return base64.b64encode(await login.page.screenshot(clip=box, timeout=8_000)).decode()

    @staticmethod
    def _in_place(login: Login) -> bool:
        return login.session.site.allows(login.page.url, login=True)

    async def _recognised(self, login: Login) -> bool:
        """True when logged_in_selector shows that the sign-in worked. Without it the person confirms."""
        session, page = login.session, login.page
        if not session.selector or not session.site.allows(page.url) or check_page(page.url):
            return False
        if await page.locator(session.site.password_selector or PASSWORD).count():
            return False
        return await page.locator(session.selector).count() > 0

    async def _picture(self, login: Login) -> dict:
        page = login.page
        if not self._in_place(login):
            host = urlsplit(page.url).hostname or ""
            if not host:
                return {"state": "open", "message": login.message}
            log.warning("%s: the login page went to %s, which is not in hosts", login.session.site.name, _short(page.url))
            if page.url.startswith("http:") and login.session.site.allows("https:" + page.url[5:], login=True):
                message = f"سایت صفحهٔ {host} را بدون https باز کرد. مدیر باید allow_http: true را در sites.yaml بگذارد."
            else:
                message = f"سایت به {host} رفت که در sites.yaml نیست. اگر مال همین سایت است، مدیر باید آن را به hosts اضافه کند."
            return {"state": "open", "message": message}
        await self._prepare(login)
        code_image = await self._code_picture(login)
        image = await page.screenshot(
            type="jpeg", quality=70, timeout=8_000, mask=[page.locator(HIDDEN)], mask_color="#d0d5dd", caret="initial"
        )
        return {
            "state": "open",
            "message": login.message,
            "filled": login.filled,
            "shared": bool(login.session.site.username and login.session.site.password),
            "code": await self._code_field(login) is not None,
            "code_image": code_image,
            "image": base64.b64encode(image).decode(),
        }

    async def _finish(self, login: Login) -> None:
        session = login.session
        selector_is_wrong = bool(session.selector) and not await login.page.locator(session.selector).count()
        async with session.lock:
            await self.reader.save_person_login(session, login.page, selector_is_wrong)
            session.check_url = ""
        login.state = "done"
        login.page = None
        session.person_signing_in = False
        log.info("%s: a person signed in", session.site.name)

    @staticmethod
    async def _close(login: Login, state: str) -> None:
        if login.state == "open":
            login.session.person_signing_in = False
            for page in list(login.page.context.pages) if login.page else []:
                try:
                    await page.close()
                except Error:
                    pass
        if login.state != "done":
            login.state = state
        login.page = None


def _short(url: str) -> str:
    """The address without its query, which can hold tokens."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


_DESCRIBE = """() => {
  const seen = (el) => { const b = el.getBoundingClientRect(); return b.width > 4 && b.height > 4; };
  const size = (el) => { const b = el.getBoundingClientRect(); return Math.round(b.width) + 'x' + Math.round(b.height); };
  const attributes = (el, names) => names.filter((n) => el.getAttribute(n)).map((n) => `${n}="${el.getAttribute(n).slice(0, 80)}"`).join(' ');
  const lines = [];
  for (const el of document.querySelectorAll('input, select, button, a[role=button], img, canvas, iframe')) {
    if (!seen(el) || el.type === 'hidden') continue;
    const tag = el.tagName.toLowerCase();
    if (tag === 'img' && el.getBoundingClientRect().width > 500) continue;
    const source = tag === 'img' || tag === 'iframe' ? ' src=' + (el.src || '').split('?')[0].slice(0, 80) : '';
    const text = tag === 'button' || tag === 'a' ? ' text=' + el.innerText.trim().slice(0, 40) : '';
    lines.push(`${tag} ${size(el)} ${attributes(el, ['type', 'name', 'id', 'placeholder', 'aria-label', 'formcontrolname', 'autocomplete'])}${source}${text}`);
  }
  return lines.slice(0, 60);
}"""


async def inspect(reader: Reader, site: Site) -> list[str]:
    """Describes the site's login page for finding out what is wrong. It types nothing and sends no form."""
    lines = [f"username in .env: {'yes' if site.username else 'NO'}   password: {len(site.password)} characters"]
    lines.append(f"hosts: {', '.join(site.hosts)}   login_hosts: {', '.join(site.login_hosts) or '-'}")
    context = await (await reader.browser()).new_context(viewport=VIEW)
    try:
        page = await context.new_page()
        page.on("framenavigated", lambda f: f is page.main_frame and lines.append(f"opened: {_short(f.url)}"))
        page.on("requestfailed", lambda r: lines.append(f"failed: {_short(r.url)} {r.failure}"))
        try:
            lines.append(f"status: {await reader._open(page, site.login_url)}")
        except Error as exc:
            problem = reader._explain(exc)
            lines.append(f"NOT OPENED: {problem.code} {problem.detail}")
            return lines
        await page.wait_for_timeout(3_000)
        lines.append(f"title: {await page.title()}")
        lines.append(f"address allowed: {'yes' if site.allows(page.url, login=True) else 'NO, add this host to hosts'}")
        password = page.locator(site.password_selector or PASSWORD).first
        found = await password.count() > 0
        code = found and await password.evaluate(_MARK_CODE)
        picture = await page.locator(CODE_IMAGE).count() > 0
        lines.append(f"password field: {found}   code field: {bool(code)}   code picture: {picture}")
        for frame in page.frames:
            try:
                parts = await frame.evaluate(_DESCRIBE)
            except Error:
                continue
            if parts:
                lines += [f"--- {'page' if frame is page.main_frame else 'frame'} {_short(frame.url)}", *parts]
        return lines
    finally:
        await context.close()
