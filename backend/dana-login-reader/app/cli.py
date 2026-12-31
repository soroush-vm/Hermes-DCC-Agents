"""Commands for the person who runs the server.

python3 -m app.cli check SITE [URL]     sign in and read one page
python3 -m app.cli login-link SITE      print the address of the login page
python3 -m app.cli inspect SITE         describe the login page, without signing in
python3 -m app.cli import-session SITE  take a session file from standard input
python3 -m app.cli forget SITE          delete the saved session
"""

import asyncio
import json
import os
import sys
import urllib.request
from urllib.parse import urlsplit

from .browser import Reader, write_private
from .config import ReaderError, load_sites
from .login import inspect


async def check(site, url: str) -> int:
    reader = Reader({site.name: site})
    try:
        page = await reader.read(url)
    except ReaderError as exc:
        print(f"FAILED {exc}")
        if exc.code in ("captcha", "manual_login_needed", "otp_needed", "page_error"):
            print(f"Sign in by hand: python3 -m app.cli login-link {site.name}")
        return 1
    finally:
        await reader.close()
    print(f"OK  {page['title']}  {page['url']}\nsigned in now: {page['signed_in_now']}\n\n{page['text'][:1500]}")
    return 0


async def describe(site) -> int:
    reader = Reader({site.name: site})
    try:
        print("\n".join(await inspect(reader, site)))
    finally:
        await reader.close()
    return 0


def login_link(name: str) -> int:
    """Asks the running service, because the login page lives there."""
    request = urllib.request.Request(
        "http://127.0.0.1:8020/login-link",
        json.dumps({"site": name}).encode(),
        {"Content-Type": "application/json", "Authorization": f"Bearer {os.environ['READER_API_KEY']}"},
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=20) as response:
        answer = json.load(response)
    print(answer.get("login_link") or f"FAILED {answer['code']}")
    return 0 if answer["ok"] else 1


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] not in ("check", "login-link", "inspect", "import-session", "forget"):
        print(__doc__)
        return 2
    command, name = sys.argv[1:3]
    site = load_sites().get(name)
    if site is None:
        print(f"There is no site named {name} in sites.yaml.")
        return 2
    if command == "check":
        url = sys.argv[3] if len(sys.argv) > 3 else f"{urlsplit(site.login_url).scheme}://{urlsplit(site.login_url).netloc}/"
        return asyncio.run(check(site, url))
    if command == "inspect":
        return asyncio.run(describe(site))
    if command == "login-link":
        # The length shows whether quotes or special characters in .env changed the password.
        print(f"username: {site.username or '-'}   password: {len(site.password)} characters")
        return login_link(name)
    if command == "forget":
        site.state_file.unlink(missing_ok=True)
        site.extra_file.unlink(missing_ok=True)
        print("Deleted. Restart the service to drop the session that is open now.")
        return 0
    state = json.load(sys.stdin)
    if not isinstance(state, dict) or not {"cookies", "origins"} <= state.keys():
        print("This is not a session file.")
        return 1
    site.extra_file.unlink(missing_ok=True)
    write_private(site.state_file, state)
    print(f"Saved. {len(state['cookies'])} cookies. The next read uses this session.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
