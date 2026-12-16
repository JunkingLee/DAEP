"""Application version and source revision stamped into the image at build time."""

from functools import cache
import json
import os
from pathlib import Path
import re


DEFAULT_VERSION = "1.1.0-dev"
BUILD_INFO_PATH = Path(__file__).with_name("_build_info.json")


@cache
def get_build_info() -> tuple[str, str | None]:
    try:
        metadata = json.loads(BUILD_INFO_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        # Source checkouts have no stamp. Do not guess the current revision.
        return DEFAULT_VERSION, None
    return metadata.get("version") or DEFAULT_VERSION, metadata.get("revision") or None


def write_build_info(version: str, revision: str) -> None:
    version = version.strip()
    revision = revision.strip().lower()
    if version and not re.fullmatch(
        r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?", version
    ):
        raise ValueError("DAEP_BUILD_VERSION must be a release or pre-release version")
    if revision and not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("DAEP_BUILD_REVISION must be a full Git SHA")
    BUILD_INFO_PATH.write_text(
        json.dumps({"version": version, "revision": revision}) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    write_build_info(os.getenv("DAEP_BUILD_VERSION", ""), os.getenv("DAEP_BUILD_REVISION", ""))
