"""Settings loaded from environment variables (or a local .env file).

Nothing secret is ever hard-coded here. Run `python scripts/setup.py`
to generate a .env file with a fresh encryption key and password hash.
"""
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader so we don't need another dependency."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    teller_application_id: str
    teller_environment: str  # sandbox | development | production
    teller_cert_path: str | None
    teller_key_path: str | None
    encryption_key: str
    password_hash: str
    db_path: str
    sync_interval_hours: float
    secure_cookies: bool
    history_days: int


def load_settings() -> Settings:
    _load_dotenv(ROOT / ".env")
    env = os.environ.get("TELLER_ENVIRONMENT", "sandbox").lower()
    if env not in {"sandbox", "development", "production"}:
        raise RuntimeError("TELLER_ENVIRONMENT must be sandbox, development or production")
    settings = Settings(
        teller_application_id=os.environ.get("TELLER_APPLICATION_ID", ""),
        teller_environment=env,
        teller_cert_path=os.environ.get("TELLER_CERT_PATH") or None,
        teller_key_path=os.environ.get("TELLER_KEY_PATH") or None,
        encryption_key=os.environ.get("ENCRYPTION_KEY", ""),
        password_hash=os.environ.get("APP_PASSWORD_HASH", ""),
        db_path=os.environ.get("DB_PATH", str(ROOT / "data" / "budget.db")),
        sync_interval_hours=float(os.environ.get("SYNC_INTERVAL_HOURS", "6")),
        secure_cookies=os.environ.get("SECURE_COOKIES", "false").lower() == "true",
        history_days=int(os.environ.get("HISTORY_DAYS", "365")),
    )
    if not settings.encryption_key or not settings.password_hash:
        raise RuntimeError("Missing ENCRYPTION_KEY or APP_PASSWORD_HASH. Run: python scripts/setup.py")
    if env != "sandbox" and not (settings.teller_cert_path and settings.teller_key_path):
        raise RuntimeError("Real bank connections need TELLER_CERT_PATH and TELLER_KEY_PATH (mTLS).")
    return settings
