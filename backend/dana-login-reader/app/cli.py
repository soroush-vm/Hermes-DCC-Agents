"""Commands for the person who runs the server.

python3 -m app.cli check SITE [URL]     sign in and read one page
python3 -m app.cli import-session SITE  take a session file from standard input
python3 -m app.cli forget SITE          delete the saved session
"""

import asyncio
import json
import sys
from urllib.parse import urlsplit

from .browser import Reader, write_state
from .config import ReaderError, load_sites


async def check(site, url: str) -> int:
    reader = Reader({site.name: site})
    try:
        page = await reader.read(url)
    except ReaderError as exc:
        print(f"FAILED {exc}")
        return 1
    finally:
        await reader.close()
    print(f"OK  {page['title']}  {page['url']}\nsigned in now: {page['signed_in_now']}\n\n{page['text'][:1500]}")
    return 0


def main() -> int:
    if len(sys.argv) < 3 or sys.argv[1] not in ("check", "import-session", "forget"):
        print(__doc__)
        return 2
    command, name = sys.argv[1:3]
    site = load_sites().get(name)
    if site is None:
        print(f"There is no site named {name} in sites.yaml.")
        return 2
    if command == "check":
        url = sys.argv[3] if len(sys.argv) > 3 else f"{urlsplit(site.login_url).scheme}://{site.hosts[0]}/"
        return asyncio.run(check(site, url))
    if command == "forget":
        site.state_file.unlink(missing_ok=True)
        print("Deleted. Restart the service to drop the session that is open now.")
        return 0
    state = json.load(sys.stdin)
    if not isinstance(state, dict) or not {"cookies", "origins"} <= state.keys():
        print("This is not a session file.")
        return 1
    write_state(site, state)
    print(f"Saved. {len(state['cookies'])} cookies. The next read uses this session.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
