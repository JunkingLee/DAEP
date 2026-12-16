from dataclasses import dataclass, field
import os
from pathlib import Path

from app.core.build_info import get_build_info


@dataclass(frozen=True)
class Settings:
    app_name: str = "DAEP Enterprise Platform API"
    version: str = field(default_factory=lambda: get_build_info()[0])
    description: str = "Task-centric distributed agent engineering platform"
    web_dist: Path = Path(__file__).resolve().parents[2] / "web2.0" / "dist"
    admin_token: str = field(
        default_factory=lambda: os.getenv("DAEP_ADMIN_TOKEN", "change-me-before-use"), repr=False
    )
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(os.getenv("CORS_ORIGINS", "http://localhost:3000").split(","))
    )
    revision: str | None = field(default_factory=lambda: get_build_info()[1])
