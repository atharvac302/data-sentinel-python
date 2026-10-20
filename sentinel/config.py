from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./data_sentinel.db"
    max_upload_mb: int = Field(default=50, ge=1, le=512)
    max_database_scan_mb: int = Field(default=50, ge=1, le=512)
    max_rows: int = Field(default=250_000, ge=1, le=2_000_000)
    max_columns: int = Field(default=500, ge=1, le=2_000)
    api_key: str = ""
    postgres_allowed_hosts: str = ""
    redacted_columns: str = ""
    retention_days: int = Field(default=30, ge=1)
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
