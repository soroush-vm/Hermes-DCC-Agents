from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Enterprise Agent Platform"
    environment: str = "development"
    database_url: str = "postgresql+psycopg://platform:platform@db:5432/platform"
    storage_root: str = "/app/storage"

    # Must be the same value as Open WebUI's WEBUI_SECRET_KEY
    jwt_secret: str
    jwt_algorithm: str = "HS256"


settings = Settings()
