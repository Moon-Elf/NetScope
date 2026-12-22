from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NETSCOPE_", extra="ignore")

    database_path: Path = Field(default=BACKEND_DIR / "netscope.db")

    def resolved_database_path(self) -> Path:
        path = self.database_path.expanduser()
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path.resolve()


settings = Settings()
