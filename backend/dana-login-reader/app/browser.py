"""Opens pages in a real browser and signs in when the site asks for it. Read-only after sign-in."""

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import pyotp
from playwright.async_api import Browser, BrowserContext, Error, Page, TimeoutError as PWTimeout, async_playwright

from .config import ReaderError, Site

log = logging.getLogger("uvicorn.error")

NAV_TIMEOUT = 45_000
LOGIN_WAIT = 25.0
MAX_LOGIN_FAILURES = 2  # then stop, so that the site does not lock the account
MAX_SCROLLS = 25

# Some sites answer a visitor who is not signed in with an error page instead of the login form.
ERROR_PAGE = re.compile(r"(?i)/(error|40[134]|not-?found|access-?denied|unauthori[sz]ed|forbidden)([/.?]|$)")

# Some sites show a security code to a signed-in visitor who opened many pages. Only a person answers it.
CHECK_PAGE = re.compile(r"(?i)/captcha/?$")

PASSWORD = "input[type=password]:visible"
USERNAME = ", ".join(
    f"{field}:visible"
    for field in (
        "input[autocomplete~=username]",
        "input[type=email]",
        "input[name*=user i]",
        "input[id*=user i]",
        "input[name*=login i]:not([type=submit]):not([type=button]):not([type=checkbox])",
        "input[name*=email i]",
        "input[type=tel]",
    )
)
TEXT_FIELD = "input[type=text]:visible, input:not([type]):visible"
OTP = ", ".join(
    f"{field}:visible"
    for field in ("input[autocomplete=one-time-code]", "input[name*=otp i]", "input[id*=otp i]", "input[name*=totp i]")
)
CAPTCHA = ", ".join(
    f"{field}:visible"
    for field in (
        "input[name*=captcha i]:not([type=hidden])",
        "input[id*=captcha i]:not([type=hidden])",
        "img[src*=captcha i]",
        "iframe[src*='recaptcha/'][src*=anchor]:not([src*='size=invisible'])",
        "iframe[src*='hcaptcha.com']",
        "iframe[src*='challenges.cloudflare.com']",
    )
)

_EXTRACT = "(options) => {\n%s\nreturn globalThis.__danaExtract(options);\n}" % (
    Path(__file__).with_name("extract.js").read_text(encoding="utf-8")
)


class Session:
    """The signed-in browser context of one site. Everyone shares it."""

    def __init__(self, site: Site):
        self.site = site
        self.lock = asyncio.Lock()
        self.context: BrowserContext | None = None
        self.state_mtime = 0.0
        self.failures = 0
        self.signed_in = False  # known from a sign-in since this service started
        self.person_signing_in = False
        self.check_url = ""  # the page that the site covered with a security code
        self.extra = read_extra(site)

    @property
    def selector(self) -> str:
        """logged_in_selector, unless a person confirmed a sign-in that it did not recognise."""
        return "" if self.extra.get("selector_is_wrong") == self.site.logged_in_selector else self.site.logged_in_selector


class Reader:
    def __init__(self, sites: dict[str, Site]):
        self.sites = sites
        self.sessions = {name: Session(site) for name, site in sites.items()}
        self._playwright = None
        self._browser: Browser | None = None
        self._launching = asyncio.Lock()

    async def close(self) -> None:
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()

    async def browser(self) -> Browser:
        async with self._launching:
            if self._browser is None or not self._browser.is_connected():
                if self._playwright is None:
                    self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(
                    chromium_sandbox=os.environ.get("BROWSER_SANDBOX", "true").lower() != "false",
                    # The browser does not need the passwords that this process holds.
                    env={key: os.environ[key] for key in ("PATH", "HOME", "LANG", "TZ") if key in os.environ},
                )
                for session in self.sessions.values():
                    session.context = None
            return self._browser

    def site_for(self, url: str) -> Site:
        for site in self.sites.values():
            if site.allows(url):
                if site.is_risky(url):
                    raise ReaderError("risky_url")
                return site
        raise ReaderError("site_not_configured")

    # ---------- reading ----------

    async def read(self, url: str, full_page=False, include_links=False, scroll=False) -> dict:
        site = self.site_for(url)
        session = self.sessions[site.name]
        if session.person_signing_in:
            raise ReaderError("manual_login_needed")
        async with session.lock:
            page = await (await self.context(session)).new_page()
            try:
                signed_in_now = await self.open_signed_in(page, session, url)
                if site.ready_selector:
                    try:
                        await page.locator(site.ready_selector).first.wait_for(state="visible", timeout=15_000)
                    except PWTimeout:
                        pass  # Other pages of the site may not have this element.
                if scroll:
                    await self._scroll(page)
                result = await self._extract(page, site, full_page, include_links)
                self._check_place(page, site)
                await self.save(session)
                result.update(site=site.name, signed_in_now=signed_in_now)
                return result
            except Error as exc:
                raise self._explain(exc) from exc
            finally:
                try:
                    await page.close()
                except Error:
                    pass

    async def open_signed_in(self, page: Page, session: Session, url: str) -> bool:
        """Opens a page and signs in first when that is needed. Says whether it signed in now."""
        site = session.site
        status = await self._open(page, url)
        self._check_code(page, session, url)
        error = _error_page(page, url, status)
        signed_in_now = False
        if await self._needs_login(page, session) or (error and not session.signed_in):
            await self._login(page, session)
            signed_in_now = True
            status = await self._open(page, url)
            self._check_code(page, session, url)
            if await self._needs_login(page, session):
                raise ReaderError("login_not_kept")
            error = _error_page(page, url, status)
        self._check_place(page, site)
        if error:
            raise ReaderError("page_error", error)
        return signed_in_now

    @staticmethod
    def _check_code(page: Page, session: Session, url: str) -> None:
        if check_page(page.url) and not check_page(url):
            session.check_url = url
            raise ReaderError("site_check")

    async def context(self, session: Session) -> BrowserContext:
        """The site's browser context. Call it with session.lock held."""
        browser = await self.browser()
        file = session.site.state_file
        mtime = file.stat().st_mtime if file.exists() else 0.0
        if session.context and mtime != session.state_mtime:
            # The saved session was imported or deleted from outside.
            await session.context.close()
            session.context = None
            session.failures = 0
            session.signed_in = False
            session.extra = read_extra(session.site)
        if session.context is None:
            session.context = await browser.new_context(
                storage_state=str(file) if mtime else None,
                viewport={"width": 1366, "height": 900},
                accept_downloads=True,
                service_workers="block",
            )
            session.context.set_default_timeout(15_000)
            if stored := session.extra.get("session_storage"):
                await session.context.add_init_script(_RESTORE_SESSION_STORAGE % json.dumps(stored))
            session.state_mtime = mtime
        return session.context

    async def save(self, session: Session) -> None:
        state = await session.context.storage_state(indexed_db=True)
        session.state_mtime = write_private(session.site.state_file, state)

    async def save_person_login(self, session: Session, page: Page, selector_is_wrong: bool) -> None:
        """Keeps a sign-in that a person finished on the login page. Call it with session.lock held."""
        stored = await page.evaluate("() => ({ origin: location.origin, items: { ...sessionStorage } })")
        session.extra = {"session_storage": stored if stored["items"] else None}
        if selector_is_wrong:
            session.extra["selector_is_wrong"] = session.site.logged_in_selector
            log.warning("%s: logged_in_selector was not found after sign-in, so it is ignored", session.site.name)
        write_private(session.site.extra_file, session.extra)
        await self.save(session)
        session.signed_in = True
        session.failures = 0
        # The next read opens a new context, which also gets the saved sessionStorage.
        await session.context.close()
        session.context = None

    @staticmethod
    async def _open(page: Page, url: str) -> int | None:
        response = await page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        await _settle(page)
        return response.status if response else None

    @staticmethod
    def _check_place(page: Page, site: Site) -> None:
        if not site.allows(page.url):
            raise ReaderError("left_site", urlsplit(page.url).hostname or "")

    @staticmethod
    async def _scroll(page: Page) -> None:
        """Scrolls down so that long lists load. Stops when the page no longer grows."""
        height = 0
        for _ in range(MAX_SCROLLS):
            new_height = await page.evaluate(
                "() => { const h = document.documentElement.scrollHeight; window.scrollTo(0, h); return h; }"
            )
            if new_height == height:
                break
            height = new_height
            await page.wait_for_timeout(700)
        await _settle(page)

    @staticmethod
    async def _extract(page: Page, site: Site, full_page: bool, include_links: bool) -> dict:
        options = {"fullPage": full_page, "includeLinks": include_links}
        top = await page.main_frame.evaluate(_EXTRACT, options)
        if top["isPdf"]:
            raise ReaderError("file_not_page")
        texts, notes, skipped = [top["text"]], list(top["notes"]), 0
        for frame in page.frames[1:]:
            try:
                element = await frame.frame_element()
                box = await element.bounding_box()
                if not box or box["width"] < 50 or box["height"] < 50 or not await element.is_visible():
                    continue
                if not site.allows(frame.url) and frame.url not in ("about:srcdoc", "about:blank"):
                    skipped += 1
                    continue
                part = await frame.evaluate(_EXTRACT, options)
            except Error:
                continue  # The frame went away while it was read.
            if part["text"]:
                texts.append(part["text"])
            notes += [note for note in part["notes"] if note not in notes]
        if skipped:
            notes.append(f"{skipped} embedded part(s) from other sites were not read.")
        return {
            "title": top["title"],
            "url": page.url,
            "text": "\n\n---\n\n".join(text for text in texts if text),
            "notes": notes,
        }

    # ---------- signing in ----------

    @staticmethod
    async def _needs_login(page: Page, session: Session) -> bool:
        site = session.site
        if session.selector:
            try:
                await page.locator(session.selector).first.wait_for(state="attached", timeout=5_000)
                return False
            except PWTimeout:
                return True
        if site.login_hosts and not site.allows(page.url) and site.allows(page.url, login=True):
            return True
        if _same_page(page.url, site.login_url):
            return True
        return await page.locator(site.password_selector or PASSWORD).count() > 0

    async def _login(self, page: Page, session: Session) -> None:
        site = session.site
        if site.manual_login:
            raise ReaderError("manual_login_needed")
        if not site.username or not site.password:
            raise ReaderError("no_credentials")
        if session.failures >= MAX_LOGIN_FAILURES:
            raise ReaderError("login_blocked")

        log.info("%s: signing in", site.name)
        await self._open(page, site.login_url)
        if not await self._needs_login(page, session):
            session.signed_in = True
            return  # The site sent a signed-in visitor on.
        password = page.locator(site.password_selector or PASSWORD).first
        # Many forms are drawn by JavaScript a moment after the page has loaded.
        try:
            first_field = page.locator(site.username_selector or USERNAME)
            await password.or_(first_field).first.wait_for(state="visible", timeout=10_000)
        except PWTimeout:
            pass  # The username may be a plain text field; the search below also covers that.
        username = await self._username_field(page, site)
        if await page.locator(CAPTCHA).count():
            raise ReaderError("captcha")
        if username is None and not await password.count():
            raise ReaderError("form_not_found")

        if username is not None:
            self._check_login_place(page, site)
            await username.fill(site.username)
        if not await password.count():  # Two steps: the password comes on the next screen.
            await self._submit(page, site, username)
            try:
                await password.wait_for(state="visible", timeout=15_000)
            except PWTimeout:
                raise ReaderError("form_not_found", await self._page_message(page, site)) from None
            if await page.locator(CAPTCHA).count():
                raise ReaderError("captcha")
        self._check_login_place(page, site)
        await password.fill(site.password)
        session.failures += 1  # Cleared below when the sign-in works.
        await self._submit(page, site, password)
        await self._wait_signed_in(page, session)
        session.failures = 0
        session.signed_in = True
        await self.save(session)
        log.info("%s: signed in", site.name)

    async def _wait_signed_in(self, page: Page, session: Session) -> None:
        site = session.site
        otp = page.locator(site.otp_selector or OTP).first
        otp_sent = False
        deadline = time.monotonic() + LOGIN_WAIT
        while time.monotonic() < deadline:
            await page.wait_for_timeout(500)
            try:
                if await otp.count():
                    if not site.totp_secret:
                        raise ReaderError("otp_needed")
                    if not otp_sent:
                        self._check_login_place(page, site)
                        await otp.fill(await _fresh_code(site.totp_secret))
                        await self._submit(page, site, otp)
                        otp_sent = True
                        deadline = time.monotonic() + LOGIN_WAIT
                    continue
                if session.selector:
                    if await page.locator(session.selector).count():
                        return
                elif not await page.locator(site.password_selector or PASSWORD).count():
                    await _settle(page)
                    if await otp.count():
                        continue
                    if not await self._needs_login(page, session):
                        return
            except Error as exc:
                if "navigat" not in str(exc) and "context was destroyed" not in str(exc):
                    raise
        if await page.locator(CAPTCHA).count():
            raise ReaderError("captcha")
        raise ReaderError("login_failed", await self._page_message(page, site))

    @staticmethod
    async def _username_field(page: Page, site: Site):
        if site.username_selector:
            field = page.locator(site.username_selector).first
            return field if await field.count() else None
        password = page.locator(site.password_selector or PASSWORD).first
        areas = [page.locator("form").filter(has=password)] if await password.count() else []
        for area in [*areas, page]:
            for selector in (USERNAME, TEXT_FIELD):
                field = area.locator(selector).first
                if await field.count():
                    return field
        return None

    @staticmethod
    async def _submit(page: Page, site: Site, field) -> None:
        button = page.locator(site.submit_selector) if site.submit_selector else None
        if button is not None and await button.count():
            await button.first.click()
        else:
            await field.press("Enter")

    @staticmethod
    def _check_login_place(page: Page, site: Site) -> None:
        """The password is typed only on hosts named in sites.yaml."""
        if not site.allows(page.url, login=True):
            raise ReaderError("login_host_not_allowed", urlsplit(page.url).hostname or "")

    @staticmethod
    async def _page_message(page: Page, site: Site) -> str:
        """The error that the site itself shows, if any."""
        try:
            texts = await page.locator(
                "[role=alert]:visible, [class*=error i]:visible, [class*=alert i]:visible, [class*=invalid i]:visible"
            ).all_inner_texts()
        except Error:
            return ""
        message = re.sub(r"\s+", " ", " ".join(texts)).strip()
        for secret in (site.password, site.username):
            if secret:
                message = message.replace(secret, "***")
        return message[:200]

    @staticmethod
    def _explain(exc: Error) -> ReaderError:
        text = str(exc)
        if "Download is starting" in text or "ERR_ABORTED" in text:
            return ReaderError("file_not_page")
        if isinstance(exc, PWTimeout):
            return ReaderError("timeout")
        reason = re.search(r"net::(ERR_\w+)", text)
        if reason:
            return ReaderError("site_unreachable", reason.group(1))
        # The full text can hold what was typed into the form, so it is not logged or returned.
        log.error("browser error: %s", type(exc).__name__)
        return ReaderError("browser_error")


_RESTORE_SESSION_STORAGE = """(() => {
  const saved = %s;
  if (window !== top || location.origin !== saved.origin || sessionStorage.length) return;
  for (const [key, value] of Object.entries(saved.items)) sessionStorage.setItem(key, value);
})()"""


def write_private(file: Path, data: dict) -> float:
    """Saves cookies and storage so that only this service's user can read them."""
    temporary = file.with_suffix(f".{os.getpid()}.tmp")
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as output:
        json.dump(data, output)
    temporary.replace(file)
    return file.stat().st_mtime


def read_extra(site: Site) -> dict:
    try:
        return json.loads(site.extra_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def check_page(url: str) -> bool:
    return bool(CHECK_PAGE.search(urlsplit(url).path))


def _error_page(page: Page, asked: str, status: int | None) -> str:
    """Says why the page that opened is an error page, or returns an empty string."""
    if status and status >= 400:
        return f"HTTP {status}"
    path = urlsplit(page.url).path
    if ERROR_PAGE.search(path) and path != urlsplit(asked).path:
        return f"the site opened its error page {path}"
    return ""


async def _settle(page: Page) -> None:
    try:
        await page.wait_for_load_state("networkidle", timeout=8_000)
    except PWTimeout:
        pass  # Some pages never stop loading.


async def _fresh_code(secret: str) -> str:
    totp = pyotp.TOTP(secret)
    left = totp.interval - time.time() % totp.interval
    if left < 4:
        await asyncio.sleep(left + 0.5)
    return totp.now()


def _same_page(first: str, second: str) -> bool:
    a, b = urlsplit(first), urlsplit(second)
    if (a.netloc, a.path.rstrip("/")) != (b.netloc, b.path.rstrip("/")):
        return False
    # Without a path of its own, the login page is also the home page, so only the form tells.
    return bool(b.path.strip("/")) and (not b.fragment or a.fragment == b.fragment)
