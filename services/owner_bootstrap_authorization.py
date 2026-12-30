"""Verification of deployment-signed initial-owner authorizations.

Format: v1.<payload>.<signature>, with unpadded canonical base64url segments.
The payload is UTF-8 JSON with sorted keys, compact separators and ASCII escaping.
The signature is HMAC-SHA256 over the ASCII bytes of "v1.<payload>".
Timestamps are UTC seconds in YYYY-MM-DDTHH:MM:SSZ format. The nonce is
canonical unpadded base64url encoding of 32 random bytes. The envelope limit
is 2048 ASCII characters. This module verifies authorizations and never issues
or logs them.
"""

import base64
import binascii
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re

MAX_AUTHORIZATION_LENGTH = 2048
MAX_LIFETIME = timedelta(minutes=5)
PURPOSE = "initial_owner_bootstrap"
_FIELDS = frozenset({
    "organization_id", "actor_user_id", "target_membership_id", "purpose",
    "issued_at", "expires_at", "nonce",
})
_SEGMENT = re.compile(r"[A-Za-z0-9_-]+", re.ASCII)
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", re.ASCII)


class BootstrapAuthorizationError(ValueError):
    """The authorization or verification configuration is invalid."""


@dataclass(frozen=True, slots=True)
class VerifiedBootstrapAuthorization:
    organization_id: int
    actor_user_id: int
    target_membership_id: int
    issued_at: datetime
    expires_at: datetime


def _invalid():
    raise BootstrapAuthorizationError("Invalid bootstrap authorization.") from None


def _decode(segment: str) -> bytes:
    if not _SEGMENT.fullmatch(segment):
        _invalid()
    try:
        raw = base64.b64decode(segment + "=" * (-len(segment) % 4), altchars=b"-_", validate=True)
    except (ValueError, binascii.Error):
        _invalid()
    if base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii") != segment:
        _invalid()
    return raw


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _invalid()
        result[key] = value
    return result


def _timestamp(value) -> datetime:
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        _invalid()
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        _invalid()


def verify_owner_bootstrap_authorization(
    authorization: str, *, organization_id: int, actor_user_id: int,
    target_membership_id: int, verification_key: bytes, at: datetime,
) -> VerifiedBootstrapAuthorization:
    """Verify bindings and validity at an aware instant.

    The explicit decision time is intended for trusted callers and tests only.
    """
    if type(verification_key) is not bytes or len(verification_key) < 32:
        raise BootstrapAuthorizationError("A dedicated verification key of at least 32 bytes is required.")
    expected = (organization_id, actor_user_id, target_membership_id)
    if any(type(value) is not int or value <= 0 for value in expected):
        _invalid()
    if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
        raise BootstrapAuthorizationError("Decision time must be timezone-aware.") from None
    at = at.astimezone(timezone.utc)
    if not isinstance(authorization, str) or len(authorization) > MAX_AUTHORIZATION_LENGTH:
        _invalid()
    parts = authorization.split(".")
    if len(parts) != 3 or parts[0] != "v1":
        _invalid()
    version, payload, signature = parts
    supplied = _decode(signature)
    if len(supplied) != hashlib.sha256().digest_size or not _SEGMENT.fullmatch(payload):
        _invalid()
    calculated = hmac.new(verification_key, f"{version}.{payload}".encode("ascii"), hashlib.sha256).digest()
    if not hmac.compare_digest(calculated, supplied):
        _invalid()
    raw = _decode(payload)
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError, RecursionError):
        _invalid()
    if not isinstance(data, dict) or set(data) != _FIELDS:
        _invalid()
    # Require one representation for each accepted payload.
    try:
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    except (ValueError, TypeError, RecursionError, UnicodeError):
        _invalid()
    if raw != canonical:
        _invalid()
    ids = tuple(data[key] for key in ("organization_id", "actor_user_id", "target_membership_id"))
    if any(type(value) is not int or value <= 0 for value in ids) or ids != expected:
        _invalid()
    if data["purpose"] != PURPOSE or not isinstance(data["nonce"], str):
        _invalid()
    if len(_decode(data["nonce"])) != 32:
        _invalid()
    issued = _timestamp(data["issued_at"])
    expires = _timestamp(data["expires_at"])
    if not issued < expires or expires - issued > MAX_LIFETIME or not issued <= at < expires:
        _invalid()
    return VerifiedBootstrapAuthorization(*ids, issued, expires)
