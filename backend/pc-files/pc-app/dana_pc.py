"""DanaPC: lets the user's own chat read files from the folders the user has allowed on this computer.

    dana_pc.py                opens the window: connect with a code, choose the allowed folders
    dana_pc.py --background   does the work; started by the window and when the user signs in to the computer

It asks the server for work and answers it. It opens no port, needs no admin rights, and only reads:
nothing here writes to, renames or deletes the user's files. Python standard library only.
"""

import json
import os
import platform
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

SERVER = "http://192.168.1.185:8016"  # what a new installation suggests
WINDOWS = os.name == "nt"
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic", ".heif", ".avif", ".jfif"}
# What the chat can read (file-tools for documents, pc-bridge for the pictures)
TYPES = {".xlsx", ".xlsm", ".xls", ".csv", ".docx", ".doc", ".txt", ".md", ".pdf"} | IMAGES
LISTED = TYPES | {".svg"}  # .svg: only the name, the server cannot open it
MAX_LIST, MAX_FOUND, SEARCH_SECONDS = 200, 50, 30

HOME = Path(os.environ["APPDATA"]) / "DanaPC" if WINDOWS else Path.home() / ".config" / "danapc"
CONFIG, STATUS, LOG, LOCK = HOME / "config.json", HOME / "status.json", HOME / "history.log", HOME / "lock"


# ---------- Small files the window and the background process share ----------

def read_json(path):
    for _ in range(5):
        try:
            return json.loads(path.read_text("utf-8"))
        except PermissionError:  # Windows: the other process is replacing it right now
            time.sleep(0.05)
        except (OSError, ValueError):
            break
    return {}


def write_json(path, data):
    HOME.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # config.json holds the key
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    for attempt in range(20):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def config():
    return {"server": SERVER, "key": "", "folders": [], **read_json(CONFIG)}


def update_config(**changes):
    write_json(CONFIG, {**config(), **changes})


def set_status(state, **extra):
    write_json(STATUS, {**read_json(STATUS), "state": state, "time": time.time(), **extra})


# ---------- Talking to the server ----------

# The server is on the local network, so the proxy settings of the computer must not be used
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(server, path, key="", body=None, timeout=60, headers=None):
    """GET without a body, otherwise POST: a dict goes as JSON, an open file as it is."""
    headers = dict(headers or {})
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if isinstance(body, dict):
        body = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(server.rstrip("/") + path, data=body, headers=headers)
    with opener.open(req, timeout=timeout) as response:
        return json.loads(response.read())


# ---------- Reading files, only inside the allowed folders ----------

class Problem(Exception):
    """Something the user can fix; the message is shown in the chat."""


def is_inside(path, folder):
    path, folder = (os.path.normcase(os.path.normpath(p)) for p in (path, folder))
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:  # another drive, or not a full path
        return False


def allowed(text, folders):
    """The real path for what the chat asked, or a Problem if it is not in an allowed folder."""
    text = text.strip().strip("\"'").strip()
    if not os.path.isabs(text):  # "sub/report.docx": look in each allowed folder
        found = [os.path.join(f, text) for f in folders if os.path.exists(os.path.join(f, text))]
        text = found[0] if found else os.path.join(folders[0], text)
    outside = Problem(f"«{text}» داخل پوشه‌های مجاز نیست. پوشه‌های مجاز این کامپیوتر: {'، '.join(folders)}. "
                      "کاربر می‌تواند در برنامهٔ DanaPC پوشه اضافه کند.")
    # First by name, so that a path like \\other-server\share is never even touched
    if not any(is_inside(text, f) for f in folders):
        raise outside
    # Then the real place, so that a shortcut (symlink, junction) cannot lead out of the folder
    real = os.path.realpath(text)
    if not any(is_inside(real, os.path.realpath(f)) for f in folders):
        raise outside
    if not os.path.exists(real):
        raise Problem(f"«{text}» پیدا نشد. با pc_list و search دنبال نامش بگرد.")
    return os.path.normpath(text)


def visible(name):
    return not name.startswith((".", "~$", "$"))  # ~$ are the lock files of Office


def plain(name):
    """Makes Persian and Arabic letters, half-spaces and upper/lower case compare equal."""
    return name.translate({0x64A: "ی", 0x643: "ک", 0x200C: " ", 0x5F: " "}).casefold()


def describe(path):
    info = os.stat(path)
    return {"path": path, "size_kb": round(info.st_size / 1024),
            "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(info.st_mtime))}


def list_files(args, folders):
    path, words = args.get("path"), plain(args.get("search") or "").split()
    if not path and not words:
        return {"allowed_folders": folders}
    starts = [allowed(path, folders)] if path else folders
    for start in starts if path else []:
        if not os.path.isdir(start):
            raise Problem(f"«{start}» پوشه نیست. برای گرفتن خود فایل از pc_get_file استفاده کن.")
    found, subfolders, more, deadline = [], [], False, time.time() + SEARCH_SECONDS
    for start in starts:
        for folder, dirs, names in os.walk(start):
            dirs[:] = sorted(d for d in dirs if visible(d))
            if not words:
                subfolders = [os.path.join(folder, d) for d in dirs]
                dirs.clear()  # a plain list shows one level
            for name in sorted(names):
                if visible(name) and Path(name).suffix.lower() in LISTED and all(w in plain(name) for w in words):
                    try:
                        found.append(describe(os.path.join(folder, name)))
                    except OSError:  # removed meanwhile, or a broken link
                        pass
            if words and (len(found) >= MAX_FOUND or time.time() > deadline):
                more = True
                break
        if more:
            break
    limit = MAX_FOUND if words else MAX_LIST
    if len(found) > limit:  # a folder full of pictures must not push the documents out of the list
        found.sort(key=lambda f: Path(f["path"]).suffix.lower() in IMAGES)
    out = {"files": found[:limit]}
    if not words:
        out["folders"] = subfolders[:limit]
        more = len(found) > limit or len(subfolders) > limit
    if more:
        out["note"] = "همهٔ نتیجه‌ها نیست. جست‌وجو را دقیق‌تر کن یا پوشهٔ مشخصی بده."
    return out


def send_file(job, cfg):
    path = allowed(job["args"].get("path") or "", cfg["folders"])
    if os.path.isdir(path):
        raise Problem(f"«{path}» پوشه است، نه فایل. با pc_list فایل‌هایش را ببین.")
    if Path(path).suffix.lower() not in TYPES:
        raise Problem(f"این نوع فایل پشتیبانی نمی‌شود. نوع‌های مجاز: {' '.join(sorted(TYPES))}")
    size = os.path.getsize(path)
    if size > job["max_mb"] * 1024 * 1024:
        raise Problem(f"حجم فایل بیشتر از {job['max_mb']} مگابایت است.")
    with open(path, "rb") as f:
        request(cfg["server"], f"/agent/jobs/{job['id']}/file", cfg["key"], f, timeout=120,
                headers={"Content-Type": "application/octet-stream", "Content-Length": str(size),
                         "X-File-Name": quote(os.path.basename(path))})
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {path}\n")
    set_status("online", last_file=path)


def do_job(job, cfg):
    """Answers one job. Whatever goes wrong with the file becomes a message in the chat."""
    try:
        if not cfg["folders"]:
            raise Problem("کاربر هنوز هیچ پوشه‌ای را مجاز نکرده است. باید در برنامهٔ DanaPC یک پوشه اضافه کند.")
        if job["kind"] == "get":
            return send_file(job, cfg)
        answer = {"result": list_files(job["args"], cfg["folders"])}
    except Problem as exc:
        answer = {"error": str(exc)}
    except urllib.error.URLError:  # the server, not the file (HTTPError is one too)
        raise
    except PermissionError:
        answer = {"error": "سیستم‌عامل اجازهٔ خواندن این مسیر را نداد. شاید فایل در برنامهٔ دیگری قفل است."}
    except (OSError, ValueError) as exc:
        answer = {"error": f"خواندن از کامپیوتر ممکن نشد: {exc}"}
    request(cfg["server"], f"/agent/jobs/{job['id']}/result", cfg["key"], answer)


# ---------- The background process ----------

def only_one():
    """The open lock file, or None if another background process has it."""
    HOME.mkdir(parents=True, exist_ok=True)
    f = open(LOCK, "a+")
    try:
        if WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def background():
    lock = only_one()
    if not lock:
        return
    pause, wait = 2, "false"  # the first answer comes at once, so that the window can show the connection
    while (cfg := config())["key"]:  # read every time, so a change in the window works at once
        try:
            job = request(cfg["server"], f"/agent/next?wait={wait}", cfg["key"])["job"]
            set_status("online")
            pause, wait = 2, "true"
            if job:
                do_job(job, cfg)
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and config()["key"] == cfg["key"]:  # another PC was connected instead of this one
                update_config(key="")
                start_with_computer(False)
                set_status("removed")
            elif exc.code not in (401, 404, 413):  # 404, 413: the chat already has its answer
                set_status("offline")
                time.sleep(pause)
        except (OSError, ValueError):  # server or network is down, or the PC just woke up
            set_status("offline")
            wait = "false"
            time.sleep(pause)
            pause = min(pause * 2, 30)


def command():
    if getattr(sys, "frozen", False):  # the .exe made by PyInstaller
        return [sys.executable, "--background"]
    python = Path(sys.executable)
    if WINDOWS and python.with_name("pythonw.exe").exists():
        python = python.with_name("pythonw.exe")  # no black window
    return [str(python), str(Path(__file__).resolve()), "--background"]


def start_background():
    how = {"creationflags": 0x00000008 | 0x00000200} if WINDOWS else {"start_new_session": True}  # detached
    subprocess.Popen(command(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     cwd=str(Path.home()), env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}, **how)


def start_with_computer(on):
    """For this user only, so no admin rights are needed."""
    if WINDOWS:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            if on:
                winreg.SetValueEx(key, "DanaPC", 0, winreg.REG_SZ, subprocess.list2cmdline(command()))
            else:
                try:
                    winreg.DeleteValue(key, "DanaPC")
                except FileNotFoundError:
                    pass
        return
    entry = Path.home() / ".config" / "autostart" / "danapc.desktop"
    if on:
        entry.parent.mkdir(parents=True, exist_ok=True)
        line = " ".join('"' + c.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"' for c in command())
        entry.write_text(f"[Desktop Entry]\nType=Application\nName=DanaPC\nExec={line}\n", "utf-8")
    else:
        entry.unlink(missing_ok=True)


# ---------- The window ----------

# English, because this window toolkit does not order Persian text correctly on every system
T = {
    "title": "DanaPC: read files from this computer", "server": "Server address", "code": "Connection code",
    "help": "In the chat, ask to connect your computer and enter the code you get here.",
    "connect": "Connect", "disconnect": "Disconnect",
    "folders": "Allowed folders (the chat sees only these, and only reads)", "add": "Add folder", "remove": "Remove from list",
    "none": "Not connected", "online": "Connected. You can close this window.", "offline": "Server not reachable. Trying again.",
    "removed": "This computer was disconnected. Get a new code.", "starting": "Connecting...",
    "no_folder": "Connected, but no folder has been added yet.",
    "bad_code": "The code is wrong or has expired. Get a new one in the chat.", "no_server": "Could not reach the server. Check the address and the network.",
    "last": "Last file sent: ",
}


def window():
    import tkinter as tk
    from tkinter import filedialog, ttk

    if WINDOWS:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on high-resolution screens
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    root.title(T["title"])
    root.minsize(520, 0)
    box = ttk.Frame(root, padding=16)
    box.pack(fill="both", expand=True)
    message, last = tk.StringVar(), tk.StringVar()
    server, code = tk.StringVar(value=config()["server"]), tk.StringVar()
    started = 0.0

    def label(parent=box, **kw):
        w = ttk.Label(parent, wraplength=480, **kw)
        w.pack(anchor="w", pady=(8, 2))
        return w

    label(textvariable=message, font=("", 11, "bold"))

    login = ttk.Frame(box)
    label(login, text=T["help"])
    label(login, text=T["server"])
    ttk.Entry(login, textvariable=server).pack(fill="x")
    label(login, text=T["code"])
    code_box = ttk.Entry(login, textvariable=code, justify="center", font=("", 16))
    code_box.pack(fill="x")

    def connect(*_):
        address = server.get().strip().rstrip("/")
        address = address if "://" in address else "http://" + address
        try:
            key = request(address, "/agent/pair", body={"code": code.get(), "name": platform.node()[:100]}, timeout=10)["key"]
        except urllib.error.HTTPError as exc:
            return message.set(T["bad_code"] if exc.code == 400 else T["no_server"])
        except (OSError, ValueError, KeyError):
            return message.set(T["no_server"])
        code.set("")
        update_config(server=address, key=key)
        set_status("starting", last_file="")
        start_with_computer(True)
        refresh()

    ttk.Button(login, text=T["connect"], command=connect).pack(fill="x", pady=(8, 0))
    code_box.bind("<Return>", connect)
    code_box.focus()

    def disconnect():
        cfg = config()
        update_config(key="")  # the background process ends when it sees this
        start_with_computer(False)
        set_status("none", last_file="")
        try:
            request(cfg["server"], "/agent/unpair", cfg["key"], {}, timeout=5)
        except (OSError, ValueError):
            pass  # without the key this computer cannot be reached anyway
        refresh()

    off = ttk.Button(box, text=T["disconnect"], command=disconnect)

    files = ttk.Frame(box)
    files.pack(fill="both", expand=True, pady=(8, 0))
    label(files, text=T["folders"])
    folders = tk.Listbox(files, height=5, width=60)
    folders.pack(fill="both", expand=True)

    def show_folders():
        folders.delete(0, "end")
        folders.insert("end", *config()["folders"])

    def add():
        chosen = filedialog.askdirectory(mustexist=True)
        if chosen:
            chosen = os.path.normpath(chosen)
            update_config(folders=[f for f in config()["folders"] if f != chosen] + [chosen])
            show_folders()

    def remove():
        chosen = [folders.get(i) for i in folders.curselection()]
        update_config(folders=[f for f in config()["folders"] if f not in chosen])
        show_folders()

    buttons = ttk.Frame(files)
    buttons.pack(anchor="w", pady=6)
    ttk.Button(buttons, text=T["add"], command=add).pack(side="left")
    ttk.Button(buttons, text=T["remove"], command=remove).pack(side="left", padx=6)
    label(textvariable=last)

    connected = None

    def refresh():
        nonlocal connected, started
        cfg, status = config(), read_json(STATUS)
        state = status.get("state", "none")
        if cfg["key"]:
            # Starts it after a restart or a crash; if it is already running, the second one just ends
            if (state == "starting" or time.time() - status.get("time", 0) > 180) and time.time() - started > 10:
                started = time.time()
                start_background()
            message.set(T["no_folder"] if state == "online" and not cfg["folders"] else T.get(state, T["starting"]))
        elif connected is not False:  # only once, so that an error message stays
            message.set(T["removed"] if state == "removed" else T["none"])
        last.set(T["last"] + status["last_file"] if status.get("last_file") else "")
        if connected != bool(cfg["key"]):
            connected = bool(cfg["key"])
            (login.pack_forget if connected else off.pack_forget)()
            if connected:
                off.pack(anchor="w", before=files)
            else:
                login.pack(fill="x", before=files)

    def tick():
        refresh()
        root.after(1000, tick)

    show_folders()
    if config()["key"]:
        start_with_computer(True)  # the program may have been moved
    tick()
    root.mainloop()


if __name__ == "__main__":
    background() if "--background" in sys.argv else window()
