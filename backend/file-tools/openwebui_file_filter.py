"""
title: File Tools Upload
description: Sends Excel, Word, PDF and image files attached in the chat to file-tools, so Hermes can work on them.
version: 0.1.0
"""

import asyncio
import inspect

import requests
from pydantic import BaseModel, Field

from open_webui.models.files import Files
from open_webui.storage.provider import Storage

EXTS = (".xlsx", ".xlsm", ".xls", ".csv", ".docx", ".doc", ".txt", ".md", ".pdf", ".png", ".jpg", ".jpeg")


async def _maybe_await(value):
    return await value if inspect.isawaitable(value) else value


class Filter:
    class Valves(BaseModel):
        api_url: str = Field(default="http://excel-tools:8013", description="Any of the three services; they share one file store")
        api_key: str = Field(default="", description="API_KEY from file-tools/.env")

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body: dict, __user__: dict = {}) -> dict:
        notes, rest = [], []
        for item in body.get("files") or []:
            info = item.get("file") or {}
            name = item.get("name") or info.get("filename") or ""
            file_id = item.get("id") or info.get("id")
            if item.get("type") != "file" or not file_id or not name.lower().endswith(EXTS):
                rest.append(item)
                continue
            try:
                notes.append(f"- {name} | file_id: {await self._send(file_id, name, __user__)}")
            except Exception as exc:
                # Leave the attachment to Open WebUI and say why the tools cannot see it
                rest.append(item)
                notes.append(f"- {name} | به ابزارهای فایل نرسید: {str(exc)[:200]}")
        if notes:
            # The tools read the file themselves, so Open WebUI does not need to paste its text into the prompt
            body["files"] = rest
            self._add_note(body, "\n\n[فایل‌های پیوست این گفتگو]\n" + "\n".join(notes))
        return body

    async def _send(self, file_id: str, name: str, user: dict) -> str:
        record = await _maybe_await(Files.get_file_by_id_and_user_id(file_id, user["id"]))
        if record is None or not record.path:
            raise RuntimeError("فایل در Open WebUI پیدا نشد")

        def send():
            with open(Storage.get_file(record.path), "rb") as f:
                return requests.post(
                    f"{self.valves.api_url.rstrip('/')}/files",
                    headers={"Authorization": f"Bearer {self.valves.api_key}"},
                    files={"file": (name, f)},
                    data={"source_id": file_id},  # the same attachment keeps the same file_id
                    timeout=60,
                )

        r = await asyncio.to_thread(send)
        if r.status_code != 200:
            raise RuntimeError(f"{r.status_code} {r.text[:150]}")
        return r.json()["file_id"]

    @staticmethod
    def _add_note(body: dict, note: str) -> None:
        for message in reversed(body.get("messages") or []):
            if message.get("role") == "user":
                if isinstance(message.get("content"), list):
                    message["content"].append({"type": "text", "text": note})
                else:
                    message["content"] = (message.get("content") or "") + note
                return
