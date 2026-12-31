"""Loads sites.yaml and the credentials that belong to each site."""

import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CONFIG_FILE = Path(os.environ.get("SITES_FILE", "/config/sites.yaml"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))

# Opening a link can change something (sign out, delete a record), so these are refused.
RISKY_URL = r"(?i)(^|[^a-z])(log-?_?out|log-?off|sign-?_?out|sign-?off|delete|remove|destroy|unsubscribe)([^a-z]|$)"


class ReaderError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


class Site(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    login_url: str
    hosts: list[str] = Field(min_length=1)
    login_hosts: list[str] = []
    username_selector: str = ""
    password_selector: str = ""
    submit_selector: str = ""
    otp_selector: str = ""
    logged_in_selector: str = ""
    ready_selector: str = ""
    manual_login: bool = False
    allow_http: bool = False
    blocked_url_pattern: str = RISKY_URL

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", value):
            raise ValueError("a site name may hold only a-z, 0-9 and -")
        return value

    @field_validator("hosts", "login_hosts")
    @classmethod
    def _hosts(cls, values: list[str]) -> list[str]:
        for value in values:
            if not re.fullmatch(r"(\*\.)?[a-zA-Z0-9.-]+(:\d+)?", value):
                raise ValueError(f"write only the host, such as portal.example.com or *.example.com, not {value!r}")
        return [value.lower() for value in values]

    @field_validator("blocked_url_pattern")
    @classmethod
    def _pattern(cls, value: str) -> str:
        re.compile(value)
        return value

    @model_validator(mode="after")
    def _login_url(self):
        if not self.allows(self.login_url, login=True):
            raise ValueError("login_url must be https (or set allow_http) and on hosts or login_hosts")
        return self

    def allows(self, url: str, login: bool = False) -> bool:
        """True when the URL is on one of this site's own hosts."""
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            return False
        if parts.scheme != "https" and not (parts.scheme == "http" and self.allow_http):
            return False
        if not parts.hostname or parts.username is not None or parts.password is not None:
            return False
        default = 443 if parts.scheme == "https" else 80
        wanted = parts.hostname if port in (None, default) else f"{parts.hostname}:{port}"
        # "*.example.com" stands for every subdomain, but not for example.com itself.
        return any(
            wanted.endswith(host[1:]) if host.startswith("*.") else wanted == host
            for host in (self.hosts + self.login_hosts if login else self.hosts)
        )

    def is_risky(self, url: str) -> bool:
        parts = urlsplit(url)
        return bool(re.search(self.blocked_url_pattern, unquote(f"{parts.path}?{parts.query}")))

    def _secret(self, kind: str) -> str:
        return os.environ.get(f"{self.name.upper().replace('-', '_')}_{kind}", "")

    @property
    def username(self) -> str:
        return self._secret("USERNAME")

    @property
    def password(self) -> str:
        return self._secret("PASSWORD")

    @property
    def totp_secret(self) -> str:
        return self._secret("TOTP_SECRET").replace(" ", "")

    @property
    def state_file(self) -> Path:
        return DATA_DIR / f"{self.name}.session.json"

    @property
    def extra_file(self) -> Path:
        """What Playwright's own state file cannot hold: sessionStorage and the person's confirmation."""
        return DATA_DIR / f"{self.name}.extra.json"


def load_sites() -> dict[str, Site]:
    raw = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) or {}
    sites = {name: Site(name=name, **(body or {})) for name, body in (raw.get("sites") or {}).items()}
    if not sites:
        raise SystemExit(f"No site is defined in {CONFIG_FILE}.")
    owner: dict[str, str] = {}
    for site in sites.values():
        for host in site.hosts:
            if owner.setdefault(host, site.name) != site.name:
                raise SystemExit(f"Host {host} is in two sites: {owner[host]} and {site.name}.")
    return sites
