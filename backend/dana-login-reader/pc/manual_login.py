"""Sign in by hand (captcha, SMS code) and save the session for the server.

pip install playwright==1.66.1
python manual_login.py SITE_NAME LOGIN_URL

It opens the Chrome installed on this computer with an empty profile.
"""

import json
import os
import sys

from playwright.sync_api import sync_playwright

if len(sys.argv) != 3:
    sys.exit(__doc__)
name, url = sys.argv[1:]
target = f"{name}.session.json"

with sync_playwright() as p:
    browser = p.chromium.launch(channel=os.environ.get("BROWSER", "chrome"), headless=False)
    context = browser.new_context(no_viewport=True)
    context.new_page().goto(url)
    input("In the browser window, sign in. When you see your account, press Enter here... ")
    state = context.storage_state(indexed_db=True)
    browser.close()

with open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
    json.dump(state, file)
print(f"Saved {target}. It gives access to your account: import it on the server, then delete it.")
