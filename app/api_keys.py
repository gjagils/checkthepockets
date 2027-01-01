"""API-sleutels voor alleen-lezen koppelingen (ACT-63).

Een sleutel is `ctp_` plus 32 willekeurige bytes. Alleen de sha256 staat in de database: de sleutel
zelf is na het aanmaken niet meer op te vragen, en een gelekte database geeft geen bruikbare sleutels.
Een trage hash (bcrypt) is hier niet nodig, want de sleutel is zelf al niet te raden.
"""
from __future__ import annotations

import datetime
import hashlib
import secrets

from sqlalchemy.orm import Session

from app import clock
from app.models import ApiKey

PREFIX = "ctp_"
MAX_KEYS_PER_USER = 10
# `last_used_at` hooguit zo vaak bijwerken, zodat niet elk verzoek schrijft.
TOUCH_INTERVAL = datetime.timedelta(minutes=5)


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def create_api_key(db: Session, user_id: int, name: str, include_amounts: bool) -> tuple[ApiKey, str]:
    """Maak een sleutel; geeft de rij en de sleutel zelf terug (die laatste alleen nu)."""
    raw = PREFIX + secrets.token_urlsafe(32)
    key = ApiKey(user_id=user_id, name=name, key_hash=hash_key(raw), hint=raw[:8],
                 include_amounts=1 if include_amounts else 0)
    db.add(key)
    db.flush()
    return key, raw


def find_api_key(db: Session, raw: str) -> ApiKey | None:
    """De sleutelrij bij een aangeboden sleutel, of None."""
    raw = (raw or "").strip()
    if not raw.startswith(PREFIX) or not 20 <= len(raw) <= 100:
        return None
    return db.query(ApiKey).filter(ApiKey.key_hash == hash_key(raw)).first()


def touch(db: Session, key: ApiKey) -> None:
    now = clock.now_utc()
    if key.last_used_at is None or now - key.last_used_at > TOUCH_INTERVAL:
        key.last_used_at = now
        db.commit()
