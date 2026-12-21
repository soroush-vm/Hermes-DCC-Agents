"""Settings for dcc-vpis, read from environment variables or a .env file.

The SMB and folder settings are the same as in dcc-filing, so the same .env values work.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "smb" talks to the file server directly; "local" uses a folder on disk
    storage: str = "smb"

    smb_server: str = "192.168.1.2"
    smb_port: int = 445
    smb_share: str = "pskda-1"
    smb_base_path: str = "PUBLIC FOLDERS/New/Test Agent DCC"
    smb_username: str = ""
    smb_password: str = ""
    smb_domain: str = ""

    local_root: str = "/data/test-agent-dcc"

    # Folder names inside the project root (same as dcc-filing)
    folder_basics: str = "00-BASICS"
    folder_outgoing: str = "921- Transmittal & Email"
    folder_received: str = "921- Received"
    folder_log: str = "_LOG"
    folder_backup: str = "_BACKUP/VPIS"

    # The working VPIS Excel, relative to the project root (next to the project folders).
    # It is created from the template on the first run, and every later change goes into it.
    vpis_master: str = "921- VPIS.xlsx"
    # The blank client VPIS in 00-BASICS; it is only read, never changed. If empty or missing,
    # the first .xlsx in 00-BASICS whose name has "Report" or "VPIS" in it is used.
    vpis_template: str = ""
    vpis_sheet: str = "VPIS"

    # Transmittal folders with a lower number are never read (old ones already in the Excel)
    tr_out_from: int = 1
    tr_in_from: int = 1

    timezone: str = "Asia/Tehran"

    plan_dir: str = "/data/plans"
    plan_ttl_minutes: int = 30

    api_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
