from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NETSCOPE_", extra="ignore")

    database_path: Path = Field(default=BACKEND_DIR / "netscope.db")
    discovery_timeout_seconds: float = Field(default=0.75, gt=0, le=5)
    discovery_max_concurrency: int = Field(default=24, ge=1, le=128)
    discovery_tcp_ports: list[int] = Field(default_factory=lambda: [22, 80, 443])
    monitoring_enabled: bool = False
    monitoring_interval_seconds: int = Field(default=60, ge=5, le=3600)
    monitoring_timeout_seconds: float = Field(default=0.75, ge=0.05, le=5)
    maximum_concurrent_checks: int = Field(default=24, ge=1, le=128)
    consecutive_failures_before_offline: int = Field(default=3, ge=1, le=10)

    @field_validator("discovery_tcp_ports")
    @classmethod
    def validate_discovery_tcp_ports(cls, ports: list[int]) -> list[int]:
        if not ports or len(ports) > 8:
            raise ValueError("Configure between one and eight TCP ports")
        if any(port < 1 or port > 65535 for port in ports):
            raise ValueError("TCP ports must be between 1 and 65535")
        if len(set(ports)) != len(ports):
            raise ValueError("TCP ports must be unique")
        return ports

    def resolved_database_path(self) -> Path:
        path = self.database_path.expanduser()
        if not path.is_absolute():
            path = BACKEND_DIR / path
        return path.resolve()


settings = Settings()
