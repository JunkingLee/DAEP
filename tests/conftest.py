import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DATABASE_URL = os.getenv("DATABASE_URL", "")
if not DATABASE_URL.startswith(("postgresql://", "postgres://")):
    raise RuntimeError("DATABASE_URL must point to PostgreSQL for the test suite")

os.environ.setdefault("DAEP_ADMIN_TOKEN", "test-admin-token-with-32-characters-minimum")
os.environ.setdefault("DAEP_WORKER_TOKEN", "test-worker-token-with-32-characters-minimum")
os.environ.setdefault("DAEP_PRIVILEGED_DATABASE_URL", DATABASE_URL)
