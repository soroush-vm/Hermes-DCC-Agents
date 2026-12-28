"""Settings, read from environment variables or a .env file.

The names are the same as in dcc-vpis, so its .env can be copied as it is.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "smb" reads from the file server; "local" reads from a folder on disk (tests)
    storage: str = "smb"

    smb_server: str = "192.168.1.2"
    smb_port: int = 445
    smb_share: str = "pskda-1"
    smb_base_path: str = "PUBLIC FOLDERS/New/Test Agent DCC"
    smb_username: str = ""
    smb_password: str = ""
    smb_domain: str = ""

    local_root: str = "/data/test-agent-dcc"

    # The Excel to search, relative to the project root
    vpis_master: str = "921- VPIS.xlsx"
    vpis_sheet: str = "VPIS"

    timezone: str = "Asia/Tehran"
    api_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
