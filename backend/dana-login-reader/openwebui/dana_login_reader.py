"""
title: DANA Login Reader
description: Reads pages behind a login through the self-hosted DANA Login Reader service, which signs in by itself or gives the user a login link. Read-only. Passwords stay on the server.
version: 1.1.0
required_open_webui_version: 0.14.0
"""

import json
from typing import Any, Awaitable, Callable, Optional

import httpx
from pydantic import BaseModel, Field

_ERRORS = {
    "service_down": "سرویس DANA Login Reader جواب نمی‌دهد. روشن بودن container و مقدار SERVICE_URL را بررسی کن.",
    "bad_key": "API_KEY ابزار با READER_API_KEY سرور یکی نیست.",
}


class Tools:
    class Valves(BaseModel):
        SERVICE_URL: str = Field(
            default="http://dana-login-reader:8020", description="Address of the DANA Login Reader service."
        )
        API_KEY: str = Field(
            default="",
            description="The READER_API_KEY value from the service's .env file.",
            json_schema_extra={"input": {"type": "password"}},
        )
        MAX_CHARS: int = Field(
            default=40000, ge=1000, le=200000, description="Characters returned per read. Longer pages are read in parts."
        )

    def __init__(self):
        self.valves = self.Valves()

    async def list_login_sites(self) -> str:
        """
        List the sites that read_login_page can sign in to.

        :return: JSON with the name and hosts of each site, or an error to tell the user.
        """
        return self._to_text(await self._call("GET", "/sites"))

    async def read_login_page(
        self,
        url: str,
        offset: int = 0,
        full_page: bool = False,
        include_links: bool = False,
        scroll: bool = False,
        __event_emitter__: Optional[Callable[[dict], Awaitable[None]]] = None,
    ) -> str:
        """
        Read a page of a site that needs a login. The service signs in by itself when needed.
        Never ask the user for a password and never pass one here.
        If the result has login_link, show the user message_for_user with the full link and stop. When they say
        that they signed in, call this again with the same url.
        It only reads: it cannot click, fill in forms or download files.

        :param url: Full address of the page, on one of the sites from list_login_sites.
        :param offset: Where to start. To continue a long page, pass next_offset from the previous result.
        :param full_page: Set true to include menus and footers, if expected content is missing.
        :param include_links: Set true when link addresses are needed, for example to find the next page to read.
        :param scroll: Set true to scroll down first, for long lists that load while scrolling.
        :return: JSON with the page text as Markdown, or an error to tell the user.
        """
        await self._status(__event_emitter__, "در حال باز کردن صفحه…", False)
        result = await self._call(
            "POST",
            "/read",
            {
                "url": url,
                "offset": offset,
                "max_chars": self.valves.MAX_CHARS,
                "full_page": full_page,
                "include_links": include_links,
                "scroll": scroll,
            },
        )
        if result.get("ok"):
            await self._status(__event_emitter__, f"خوانده شد: {result.get('title') or result.get('url')}", True)
        else:
            text = "منتظر ورود تو به سایت" if result.get("login_link") else "صفحه خوانده نشد"
            await self._status(__event_emitter__, text, True)
        return self._to_text(result)

    async def _call(self, method: str, path: str, body: Optional[dict] = None) -> dict:
        try:
            # trust_env=False: the service is on the local network, so no proxy is used.
            async with httpx.AsyncClient(timeout=240, trust_env=False) as client:
                response = await client.request(
                    method,
                    self.valves.SERVICE_URL.rstrip("/") + path,
                    json=body,
                    headers={"Authorization": f"Bearer {self.valves.API_KEY}"},
                )
            if response.status_code == 401:
                return {"ok": False, "code": "bad_key"}
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            return {"ok": False, "code": "service_down"}

    @staticmethod
    def _to_text(result: dict[str, Any]) -> str:
        if result.get("code") in _ERRORS:
            result = {**result, "message_for_user": _ERRORS[result["code"]]}
        return json.dumps(result, ensure_ascii=False)

    @staticmethod
    async def _status(emitter, description: str, done: bool) -> None:
        if emitter:
            await emitter({"type": "status", "data": {"description": description, "done": done}})
