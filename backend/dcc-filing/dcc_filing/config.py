"""Settings for dcc-filing, read from environment variables or a .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "smb" talks to the file server directly; "local" uses a folder on disk
    # (tests, or a share that is already mounted on the host).
    storage: str = "smb"

    # SMB connection: smb://192.168.1.2/pskda-1/PUBLIC FOLDERS/New/Test Agent DCC
    smb_server: str = "192.168.1.2"
    smb_port: int = 445
    smb_share: str = "pskda-1"
    smb_base_path: str = "PUBLIC FOLDERS/New/Test Agent DCC"
    smb_username: str = ""
    smb_password: str = ""
    smb_domain: str = ""  # leave empty if the account is not in a domain

    # Used when storage == "local"
    local_root: str = "/data/test-agent-dcc"

    # Folder names inside the project root
    folder_basics: str = "00-BASICS"
    folder_ours_inputs: str = "OURS-INPUTS"
    folder_vendor_inputs: str = "VENDOR-INPUTS"
    folder_outgoing: str = "921- Transmittal & Email"
    folder_received: str = "921- Received"
    folder_log: str = "_LOG"

    # First transmittal number to use when the outgoing folder holds fewer.
    # Next number = max(highest existing number, tr_start - 1) + 1
    tr_start: int = 1

    # True: all documents picked together go in one new transmittal.
    # False: each document gets its own transmittal. Either can be asked for in the chat.
    one_transmittal: bool = True

    # Transmittal template in 00-BASICS. If this file is missing, the first .docx in
    # 00-BASICS whose name has "transmittal" or "TR-0000" in it is used.
    tr_template: str = "AISPC-10-VPIS-DTA_PSM-TR-0000.docx"
    sender_logo: str = "sender_logo.png"
    project_logo: str = "project_logo.png"
    timezone: str = "Asia/Tehran"

    # Where plans are kept between "plan" and "apply" (local disk of the service)
    plan_dir: str = "/data/plans"
    plan_ttl_minutes: int = 30

    # Bearer token that Open WebUI sends; empty disables the check
    api_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
