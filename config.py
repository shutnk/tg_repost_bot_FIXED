import os
import random
from dotenv import load_dotenv

load_dotenv()


def _safe_int(key: str, default: int) -> int:
    """Безопасное чтение int из .env — не падает при невалидном значении."""
    val = os.getenv(key, "")
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


class Config:
    # BUG7 FIX: используем _safe_int вместо int(os.getenv(...))
    API_ID: int = _safe_int("API_ID", 0)
    API_HASH: str = os.getenv("API_HASH", "")
    SOURCE_CHANNEL: str = os.getenv("SOURCE_CHANNEL", "https://t.me/blvckrooom")
    DEST_CHANNEL: str = os.getenv("DEST_CHANNEL", "https://t.me/trifferi02")
    OWNER_USERNAME: str = os.getenv("OWNER_USERNAME", "esen_baevich")
    _OLD_RAW: str = os.getenv("OLD_USERNAMES", "blvckrooom,thesameseven")

    @property
    def OLD_USERNAMES(self) -> list:
        return [u.strip().lstrip("@") for u in self._OLD_RAW.split(",") if u.strip()]

    REMOVE_ALL_LINKS: bool = os.getenv("REMOVE_ALL_LINKS", "false").lower() == "true"
    DELAY_MIN: int = _safe_int("DELAY_MIN", 10)
    DELAY_MAX: int = _safe_int("DELAY_MAX", 15)
    SESSION_NAME: str = os.getenv("SESSION_NAME", "repost_session")
    DB_PATH: str = os.getenv("DB_PATH", "posted.db")
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")

    def delay_seconds(self) -> float:
        return random.uniform(self.DELAY_MIN * 60, self.DELAY_MAX * 60)
