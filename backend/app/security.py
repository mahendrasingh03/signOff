"""Password hashing, access tokens and opaque random tokens."""

import hashlib
import os
import secrets
import uuid
from datetime import timedelta

import jwt
from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from app.config import get_settings
from app.errors import unauthorized
from app.models import utcnow

# OWASP's recommended Argon2id floor is 19 MiB, 2 passes, 1 lane.
_MEMORY_KIB, _PASSES, _LANES = 19 * 1024, 2, 1


def hash_password(password: str) -> str:
    kdf = Argon2id(
        salt=os.urandom(16), length=32, iterations=_PASSES, lanes=_LANES, memory_cost=_MEMORY_KIB
    )
    return kdf.derive_phc_encoded(password.encode())


def verify_password(password: str, encoded: str) -> bool:
    try:
        Argon2id.verify_phc_encoded(password.encode(), encoded)
        return True
    except InvalidKey:
        return False


# Checked when the email is unknown, so response time does not reveal which emails exist.
DUMMY_HASH = hash_password(secrets.token_hex(16))


def new_token(prefix: str = "") -> tuple[str, str]:
    """Return (secret to hand out once, hash to store)."""
    token = prefix + secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    # The input has 256 bits of entropy, so a fast hash is safe here; passwords use Argon2.
    return hashlib.sha256(token.encode()).hexdigest()


def create_access_token(user_id: uuid.UUID) -> str:
    settings = get_settings()
    now = utcnow()
    claims = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
        "iss": "signoff",
        "aud": "signoff-api",
    }
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def read_access_token(token: str) -> uuid.UUID:
    try:
        claims = jwt.decode(
            token,
            get_settings().jwt_secret,
            algorithms=["HS256"],
            audience="signoff-api",
            issuer="signoff",
            options={"require": ["exp", "sub"]},
        )
        return uuid.UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError) as error:
        raise unauthorized("Your session has expired") from error
