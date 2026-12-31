"""Downloads the daily file that Pars Namad's own panel offers: all of the account's tender groups of one day."""

import asyncio
import logging

from playwright.async_api import Download, Error, Page
from playwright.async_api import TimeoutError as PWTimeout

from .browser import Reader, check_page
from .config import ReaderError

log = logging.getLogger("uvicorn.error")

DASHBOARD = "https://www.parsnamaddata.com/UserDashboard"
DOWNLOAD_WAIT = 240  # seconds; the file can be tens of megabytes
MAX_BYTES = 300_000_000

# Finds the smallest part of the panel that has both the download button and a date, and marks what is needed.
_MARK = """() => {
  const norm = (text) => (text || '').replace(/[يى]/g, 'ی').replace(/ك/g, 'ک').replace(/[\\s\\u200c]+/g, ' ').trim();
  const latin = (text) => text.replace(/[۰-۹]/g, (d) => d.charCodeAt(0) - 1776);
  const shown = (el) => { const b = el.getBoundingClientRect(); return b.width > 2 && b.height > 2; };
  const buttons = [...document.querySelectorAll('button, a, input[type=button], input[type=submit], [role=button], [onclick]')]
    .filter((el) => shown(el) && norm(el.innerText || el.value) === 'دانلود فایل');
  const isDate = (el) => /^1[34]\\d\\d[/-]\\d\\d?[/-]\\d\\d?$/.test(latin(norm(el.value)));
  for (const button of buttons) {
    for (let area = button.parentElement; area && area !== document.body; area = area.parentElement) {
      const date = [...area.querySelectorAll('input')].find((el) => shown(el) && isDate(el));
      if (!date) continue;
      button.setAttribute('data-dana-download', '');
      date.setAttribute('data-dana-date', '');
      area.setAttribute('data-dana-area', '');
      const wanted = 'دانلود همه گروه های من';
      let all = norm(area.innerText).includes(wanted);
      for (const list of area.querySelectorAll('select')) {
        const option = [...list.options].find((o) => norm(o.text).startsWith(wanted));
        if (!option) continue;
        all = true;
        if (list.value !== option.value) {
          list.value = option.value;
          list.dispatchEvent(new Event('change', { bubbles: true }));
        }
      }
      return { all };
    }
  }
  return null;
}"""

# Date pickers often make the field read-only, so the value is set as a script of the page would.
_SET_DATE = """(field, value) => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(field, value);
  for (const type of ['input', 'change', 'blur']) field.dispatchEvent(new Event(type, { bubbles: true }));
  return field.value;
}"""

# The panel's form without values that belong to the account, for finding out why a download failed.
_FORM = """() => {
  const area = document.querySelector('[data-dana-area]');
  const button = [...document.querySelectorAll('body *')].filter((el) => /دانلود فایل/.test(el.innerText || el.value || '')).pop();
  const part = (area || button?.closest('form, section, .card, .row, div') || document.body).cloneNode(true);
  part.querySelectorAll('script, style, svg, input[type=hidden], input[type=password]').forEach((el) => el.remove());
  return part.outerHTML.replace(/\\s+/g, ' ').slice(0, 6000);
}"""


class DownloadFailed(ReaderError):
    form = ""


async def daily_file(reader: Reader, day: str) -> bytes:
    """The zip of one day, such as 1405/10/08."""
    site = reader.site_for(DASHBOARD)
    session = reader.sessions[site.name]
    if session.person_signing_in:
        raise ReaderError("manual_login_needed")
    async with session.lock:
        context = await reader.context(session)
        page = await context.new_page()
        try:
            await reader.open_signed_in(page, session, DASHBOARD)
            data = await _download(page, day)
            await reader.save(session)
            return data
        except ReaderError as exc:
            if exc.code == "download_failed":
                exc.form = await _form(page, site)
            raise
        except Error as exc:
            raise reader._explain(exc) from exc
        finally:
            for extra in [p for p in context.pages if p is page or await _opened_by(p, page)]:
                try:
                    await extra.close()
                except Error:
                    pass


async def _opened_by(page: Page, opener: Page) -> bool:
    try:
        return await page.opener() is opener
    except Error:
        return False


async def _form(page: Page, site) -> str:
    try:
        form = await page.evaluate(_FORM)
    except Error:
        return ""
    for secret in (site.password, site.username):
        if secret:
            form = form.replace(secret, "***")
    return form


async def _download(page: Page, day: str) -> bytes:
    found = await page.evaluate(_MARK)
    if not found:
        raise DownloadFailed("download_failed", "the download button was not found")
    if not found["all"]:
        raise DownloadFailed("download_failed", "the choice for all groups was not found")
    date = page.locator("[data-dana-date]")
    if await date.input_value() != day:
        await date.evaluate(_SET_DATE, day)
        await page.wait_for_timeout(500)
        if await date.input_value() != day:
            raise DownloadFailed("download_failed", f"the date field stayed at {await date.input_value()}")

    arrived: asyncio.Future[Download] = asyncio.get_running_loop().create_future()
    messages: list[str] = []

    def on_download(download: Download) -> None:
        if not arrived.done():
            arrived.set_result(download)

    async def on_dialog(dialog) -> None:
        messages.append(dialog.message[:200])
        await dialog.dismiss()

    def follow(target: Page) -> None:
        target.on("download", on_download)
        target.on("dialog", on_dialog)

    follow(page)
    page.on("popup", follow)
    # A click through the page works also when a banner or a date picker covers the button.
    await page.locator("[data-dana-download]").evaluate("(button) => button.click()")
    try:
        download = await asyncio.wait_for(arrived, DOWNLOAD_WAIT)
        path = await asyncio.wait_for(download.path(), DOWNLOAD_WAIT)
    except (TimeoutError, PWTimeout):
        if check_page(page.url):
            raise ReaderError("site_check") from None
        raise DownloadFailed("download_failed", " ".join(messages) or "no file came") from None
    try:
        if path.stat().st_size > MAX_BYTES:
            raise DownloadFailed("download_failed", "the file is too large")
        data = path.read_bytes()
    finally:
        await download.delete()
    if not data.startswith(b"PK"):
        raise DownloadFailed("download_failed", f"the file is not a zip ({download.suggested_filename[:80]})")
    log.info("parsnamad: downloaded the file of %s, %d bytes", day, len(data))
    return data
