from dataclasses import dataclass, field
import os
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    app_name: str = "DAEP Enterprise Platform API"
    version: str = "1.0.0-rc9"
    description: str = "Task-centric distributed agent engineering platform"
    web_dist: Path = Path(__file__).resolve().parents[2] / "web2.0" / "dist"
    admin_token: str = field(
        default_factory=lambda: os.getenv("DAEP_ADMIN_TOKEN", "change-me-before-use"), repr=False
    )
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(os.getenv("CORS_ORIGINS", "http://localhost:3000").split(","))
    )
