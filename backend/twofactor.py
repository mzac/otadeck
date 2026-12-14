"""Two-factor sign-in (TOTP) helpers: secret encryption, code checks, recovery codes, login tickets.

TOTP secrets are encrypted at rest (Fernet) with a key derived from the instance secret (.jwt_secret), so a
leaked database alone reveals nothing. Recovery codes are stored only as keyed hashes.
"""

from __future__ import annotations

import io
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import UTC, datetime, timedelta

import jwt
import pyotp
import segno
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from backend import config
from backend.models import User

ISSUER = "OTADeck"
STEP_SECONDS = 30
RECOVERY_COUNT = 10
TICKET_SECONDS = 300
MAX_TICKET_ATTEMPTS = 5
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
_CODE_RE = re.compile(r"^\d{6}$")


def _derive(info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(config.JWT_SECRET.encode())


def _fernet() -> Fernet:
    # do not rename: key derivation label (existing data depends on it)
    return Fernet(base64.urlsafe_b64encode(_derive(b"tunerdeck-totp-secret-v1")))


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt_secret(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None


def new_secret() -> str:
    return pyotp.random_base32()


def otpauth_uri(username: str, secret: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=ISSUER)


def qr_svg(uri: str) -> str:
    """The QR code as a self-contained SVG (rendered here, no external service)."""
    buf = io.BytesIO()
    segno.make(uri, error="m").save(
        buf, kind="svg", scale=5, border=3, dark="#000000", light="#ffffff", xmldecl=False, svgns=True, nl=False
    )
    return buf.getvalue().decode("utf-8")


def match_totp(secret: str, code: str, after_step: int = 0, now: float | None = None) -> int | None:
    """The 30 s step the code belongs to (this one or a neighbour), or None. Steps <= `after_step` (already used)
    don't count, which is what rejects a replayed code."""
    code = code.strip().replace(" ", "")
    if not _CODE_RE.match(code):
        return None
    totp = pyotp.TOTP(secret)
    current = int((time.time() if now is None else now) // STEP_SECONDS)
    found = None
    for step in (current - 1, current, current + 1):
        if hmac.compare_digest(totp.at(step * STEP_SECONDS), code) and step > after_step:
            found = step
    return found


def looks_like_totp(code: str) -> bool:
    return bool(_CODE_RE.match(code.strip().replace(" ", "")))


def _norm_recovery(code: str) -> str:
    return re.sub(r"[\s-]", "", code).lower()


def hash_recovery(code: str) -> str:
    # do not rename: key derivation label (existing data depends on it)
    return hmac.new(_derive(b"tunerdeck-recovery-code-v1"), _norm_recovery(code).encode(), hashlib.sha256).hexdigest()


def new_recovery_codes() -> list[str]:
    out = []
    for _ in range(RECOVERY_COUNT):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        out.append(f"{raw[:5]}-{raw[5:]}")
    return out


def stored_recovery(user: User) -> list[str]:
    try:
        data = json.loads(user.recovery_codes) if user.recovery_codes else []
    except ValueError:
        return []
    return [h for h in data if isinstance(h, str)] if isinstance(data, list) else []


def encode_recovery(codes: list[str]) -> str:
    return json.dumps([hash_recovery(c) for c in codes])


def find_recovery(user: User, code: str) -> str | None:
    """The stored hash matching this recovery code, or None."""
    wanted = hash_recovery(code)
    for h in stored_recovery(user):
        if hmac.compare_digest(h, wanted):
            return h
    return None


# ── Login tickets: signed, short-lived, single use ─────────────────────────────

_ticket_state: dict[str, list] = {}  # jti -> [expiry (epoch), failed attempts, used?]


def _purge(now: float) -> None:
    for jti in [j for j, st in _ticket_state.items() if st[0] < now]:
        del _ticket_state[jti]


def create_ticket(user: User, pv: str) -> str:
    payload = {
        "kind": "2fa",
        "sub": user.username,
        "pv": pv,
        "jti": secrets.token_urlsafe(12),
        "exp": datetime.now(UTC) + timedelta(seconds=TICKET_SECONDS),
    }
    return jwt.encode(payload, config.JWT_SECRET, algorithm="HS256")


def read_ticket(ticket: str) -> dict | None:
    """Claims of a valid, unexpired, unused ticket that hasn't been guessed at too often; else None."""
    try:
        claims = jwt.decode(ticket, config.JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if claims.get("kind") != "2fa" or not claims.get("jti") or not claims.get("sub"):
        return None
    _purge(time.time())
    _exp, failures, used = _ticket_state.get(claims["jti"], [0, 0, False])
    if used or failures >= MAX_TICKET_ATTEMPTS:
        return None
    return claims


def _state(claims: dict) -> list:
    return _ticket_state.setdefault(claims["jti"], [float(claims.get("exp", time.time() + TICKET_SECONDS)), 0, False])


def burn_ticket(claims: dict) -> None:
    _state(claims)[2] = True


def ticket_failed(claims: dict) -> None:
    _state(claims)[1] += 1


# ── Checking a code the user typed (needs the database) ───────────────────────


async def check_code(db, user: User, code: str, *, consume: bool = True) -> str | None:
    """Verify an authenticator code or a recovery code for `user`: returns "totp", "recovery" or None.

    consume=True (signing in): a code is good once only. A TOTP step already used is refused (replay) and a
    recovery code is removed. consume=False (an already signed-in user confirming a sensitive action): the
    current step may be reused, and recovery codes are not accepted."""
    from sqlalchemy import update

    code = (code or "").strip()
    if not code or len(code) > 64:
        return None
    if looks_like_totp(code):
        secret = decrypt_secret(user.totp_secret)
        if secret is None:
            return None
        after = user.totp_last_step if consume else user.totp_last_step - 1
        step = match_totp(secret, code, after)
        if step is None:
            return None
        if consume:
            res = await db.execute(
                update(User).where(User.id == user.id, User.totp_last_step < step).values(totp_last_step=step)
            )
            await db.commit()
            if res.rowcount != 1:
                return None
            user.totp_last_step = step
        return "totp"
    if not consume:
        return None
    stored = user.recovery_codes
    h = find_recovery(user, code)
    if h is None:
        return None
    remaining = [x for x in stored_recovery(user) if x != h]
    res = await db.execute(
        update(User)
        .where(User.id == user.id, User.recovery_codes == stored)
        .values(recovery_codes=json.dumps(remaining))
    )
    await db.commit()
    if res.rowcount != 1:
        return None
    user.recovery_codes = json.dumps(remaining)
    return "recovery"


def clear_two_factor(user: User) -> None:
    user.totp_secret = None
    user.totp_enabled = False
    user.totp_last_step = 0
    user.recovery_codes = None
