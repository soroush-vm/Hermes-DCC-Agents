from pathlib import Path

from app.core.config.settings import settings
from app.core.storage.interfaces.storage_backend import StorageBackend


class LocalStorageBackend(StorageBackend):
    def __init__(self, root: str | None = None):
        self.root = Path(root or settings.storage_root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        relative_key = Path(key)
        if relative_key.is_absolute():
            raise ValueError("invalid storage key")
        target = (self.root / relative_key).resolve()
        if target == self.root or not target.is_relative_to(self.root):
            raise ValueError("invalid storage key")
        return target

    async def save(self, key: str, data: bytes) -> str:
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return key

    async def read(self, key: str) -> bytes:
        return self._resolve(key).read_bytes()

    async def exists(self, key: str) -> bool:
        return self._resolve(key).is_file()

    async def delete(self, key: str) -> None:
        target = self._resolve(key)
        if target.is_file():
            target.unlink()

    def local_path(self, key: str) -> Path | None:
        return self._resolve(key)
