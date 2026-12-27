"""Hermes tools that read files from the computer of the user who is chatting.

Why a plugin and not an MCP server like excel/word/pdf: Hermes sends the same fixed headers to an MCP
server for every user, so the server cannot know who is asking. A plugin runs inside Hermes and can read
what identity-test attached to this request after checking the signed Open WebUI token:
- current Hermes: "metadata": {"owui_user": "<user id>"} in the request body
- Hermes 0.19 and older: the header X-Hermes-Session-Key: owui:<user id>
identity-test overwrites both on every request, and the model never sees or chooses the user.
"""

import json
import os
import urllib.error
import urllib.request

from gateway.session_context import get_session_env

try:
    from gateway.session_api_turn import api_execution  # the API request that is running now
except ImportError:  # Hermes 0.19 and older
    api_execution = None

USER_PREFIX = "owui:"
# The bridge is on this server, so a proxy from the environment must not be used
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _current_user():
    """The Open WebUI user id of the running request, or "" when identity-test did not send one."""
    request = api_execution.get() if api_execution else None
    user = ((request or {}).get("relay_metadata") or {}).get("owui_user")
    if user and isinstance(user, str):
        return user
    # Current Hermes puts its own route here ("agent:main:..."), so this only matches on older versions
    key = get_session_env("HERMES_SESSION_KEY", "")
    return key[len(USER_PREFIX):] if key.startswith(USER_PREFIX) else ""


def _post(path, **body):
    """Calls pc-bridge for the current user. Always returns the JSON text the model reads."""
    user = _current_user()
    if not user:
        return json.dumps({"error": "هویت کاربر به Hermes نرسیده است. اتصال مدل در Open WebUI باید از identity-test رد شود "
                                    "(http://identity-test:8000/v1) و identity-test باید نسخهٔ جدید باشد."}, ensure_ascii=False)
    request = urllib.request.Request(
        os.getenv("PC_BRIDGE_URL", "http://127.0.0.1:8016").rstrip("/") + path,
        data=json.dumps({"user": user, **body}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {os.getenv('PC_BRIDGE_KEY', '')}"})
    try:
        with _opener.open(request, timeout=150) as response:
            return response.read().decode()
    except urllib.error.HTTPError as exc:
        try:
            message = json.loads(exc.read())["detail"]
        except Exception:
            message = f"pc-bridge: HTTP {exc.code}"
        return json.dumps({"error": message}, ensure_ascii=False)
    except OSError as exc:
        return json.dumps({"error": f"pc-bridge جواب نمی‌دهد: {exc}"}, ensure_ascii=False)


def pc_connect(args, **_):
    return _post("/code")


def pc_list(args, **_):
    return _post("/call", kind="list", args={"path": args.get("path") or "", "search": args.get("search") or ""})


def pc_get_file(args, **_):
    return _post("/call", kind="get", args={"path": args.get("path") or ""})


TOOLS = [
    (pc_connect, "Gives a one-time code that connects the user's own computer to this chat. Use it when the user asks to "
                 "connect their computer, or when another pc_ tool says that no computer is connected. Tell the user to "
                 "open the DanaPC program on their computer and enter the code there.", {}, []),
    (pc_list, "Lists or searches files on the user's own computer. Without path: the folders the user has allowed. "
              "With path: the files and folders in it. With search: files whose name contains all the given words, in "
              "the path and its subfolders, or in all allowed folders. Search when the user gives a name but no full path.",
     {"path": {"type": "string", "description": r"Folder on the user's computer, e.g. D:\Projects"},
      "search": {"type": "string", "description": "Words from the file name, e.g. 'report 1403'"}}, []),
    (pc_get_file, "Reads one file from the user's own computer and returns its file_id. Give that file_id to the excel, "
                  "word and pdf tools (read, edit, convert). Use it whenever the user gives a path on their computer. "
                  "Only reads: nothing on the computer is changed. For a file that may have changed, call it again.",
     {"path": {"type": "string", "description": r"Full path, as the user or pc_list gave it, e.g. D:\Projects\report.docx"}},
     ["path"]),
]


def register(ctx):
    for handler, description, properties, required in TOOLS:
        ctx.register_tool(
            name=handler.__name__, toolset="pc_files", handler=handler, description=description, emoji="💻",
            schema={"name": handler.__name__, "description": description,
                    "parameters": {"type": "object", "properties": properties, "required": required}})
