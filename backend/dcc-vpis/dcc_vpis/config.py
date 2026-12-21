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

    # The master Excel, relative to the project root. If it is missing, the first .xlsx in
    # 00-BASICS whose name has "Report" or "VPIS" in it and that has a VPIS sheet is used.
    vpis_master: str = "00-BASICS/921- Andimeshk Report.xlsx"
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
