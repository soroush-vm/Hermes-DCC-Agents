"""Settings, read from environment variables or a .env file. All three services share them."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Hermes and the Open WebUI filter send this as "Bearer <key>"
    api_key: str = ""
    # Address the user's browser can open, e.g. http://192.168.1.185:8013 (set per service in compose)
    public_url: str = "http://localhost:8013"

    data_dir: str = "/data"
    # Files older than this are deleted when a new file is saved. 0 = keep forever
    keep_days: int = 7
    max_upload_mb: int = 50

    # Scanned PDFs and images
    ocr_langs: str = "fas+eng"
    ocr_max_pages: int = 30

    # Font of new Word files
    word_font: str = "Arial"
    # Seconds LibreOffice may take for one conversion
    office_timeout: int = 180


@lru_cache
def get_settings() -> Settings:
    return Settings()
