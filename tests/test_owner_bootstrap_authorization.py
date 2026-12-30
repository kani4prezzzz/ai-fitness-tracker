import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json

import pytest

from services.owner_bootstrap_authorization import (
    BootstrapAuthorizationError,
    MAX_AUTHORIZATION_LENGTH,
    verify_owner_bootstrap_authorization,
)

KEY = b"test-only-key-do-not-use-in-deployment"
NOW = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)


def encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def payload():
    return {
        "organization_id": 1, "actor_user_id": 2, "target_membership_id": 3,
        "purpose": "initial_owner_bootstrap", "issued_at": "2026-05-01T12:00:00Z",
        "expires_at": "2026-05-01T12:05:00Z", "nonce": encode(bytes(range(32))),
    }


def sign(raw, version="v1"):
    message = f"{version}.{encode(raw)}"
    signature = hmac.new(KEY, message.encode("ascii"), hashlib.sha256).digest()
    return f"{message}.{encode(signature)}"


def token(data):
    return sign(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii"))


def verify(value, **kwargs):
    args = dict(organization_id=1, actor_user_id=2, target_membership_id=3,
                verification_key=KEY, at=NOW)
    args.update(kwargs)
    return verify_owner_bootstrap_authorization(value, **args)


def test_valid_and_inclusive_issuance_exclusive_expiration():
    result = verify(token(payload()))
    assert (result.organization_id, result.actor_user_id, result.target_membership_id) == (1, 2, 3)
    assert result.issued_at == NOW
    assert result.expires_at == NOW + timedelta(minutes=5)
    verify(token(payload()), at=NOW + timedelta(minutes=5, microseconds=-1))
    for at in (NOW - timedelta(microseconds=1), NOW + timedelta(minutes=5)):
        with pytest.raises(BootstrapAuthorizationError):
            verify(token(payload()), at=at)


@pytest.mark.parametrize("key", [None, "", "x" * 32, b"", b"x" * 31, bytearray(KEY)])
def test_key_validation(key):
    with pytest.raises(BootstrapAuthorizationError):
        verify(token(payload()), verification_key=key)


@pytest.mark.parametrize("field,value", [
    ("organization_id", True), ("actor_user_id", 0), ("target_membership_id", -1),
    ("organization_id", 9), ("actor_user_id", "2"), ("target_membership_id", 4),
    ("purpose", "other"), ("nonce", ""), ("nonce", encode(b"x" * 31)),
    ("nonce", encode(b"x" * 33)), ("nonce", "a" * 43 + "="),
    ("issued_at", "2026-05-01T12:00:01Z"),
    ("issued_at", "2026-05-01T12:00:00+00:00"),
    ("issued_at", "2026-02-30T12:00:00Z"),
    ("expires_at", "2026-05-01T12:00:00Z"),
    ("expires_at", "2026-05-01T12:05:01Z"),
    ("expires_at", "2026-05-01T11:59:59Z"),
])
def test_invalid_payload_values(field, value):
    data = payload()
    data[field] = value
    with pytest.raises(BootstrapAuthorizationError):
        verify(token(data))


@pytest.mark.parametrize("field", ["organization_id", "actor_user_id", "target_membership_id"])
def test_expected_bindings_reject_boolean_and_mismatch(field):
    for value in (True, 99):
        with pytest.raises(BootstrapAuthorizationError):
            verify(token(payload()), **{field: value})


def test_strict_structure_and_encoding():
    valid = token(payload())
    version, body, signature = valid.split(".")
    data = payload()
    del data["nonce"]
    extra = {**payload(), "extra": 1}
    raw = json.dumps(payload(), sort_keys=True, separators=(",", ":"))
    duplicate = raw[:-1] + ',"organization_id":1}'
    invalid = [
        "", "x" * (MAX_AUTHORIZATION_LENGTH + 1), None, valid + ".extra",
        sign(raw.encode(), "v2"), f"{version}.{body}.{signature[:-1]}!",
        f"{version}.{body}.{encode(b'x' * 32)}", f"{version}.{body}=.{signature}",
        sign(json.dumps(data).encode()), sign(json.dumps(extra).encode()),
        sign(duplicate.encode()), sign(json.dumps(payload()).encode()),
        sign(b"\xff"), sign(b"[]"),
    ]
    for value in invalid:
        with pytest.raises(BootstrapAuthorizationError):
            verify(value)


def test_naive_decision_time_and_wrong_key_rejected():
    with pytest.raises(BootstrapAuthorizationError):
        verify(token(payload()), at=NOW.replace(tzinfo=None))
    with pytest.raises(BootstrapAuthorizationError):
        verify(token(payload()), verification_key=b"another-test-key" * 3)


def test_tampered_payload_retains_original_signature():
    version, body, signature = token(payload()).split(".")
    changed = token({**payload(), "organization_id": 9}).split(".")[1]
    with pytest.raises(BootstrapAuthorizationError):
        verify(f"{version}.{changed}.{signature}")


def test_tampered_version_retains_original_signature():
    _, body, signature = token(payload()).split(".")
    with pytest.raises(BootstrapAuthorizationError):
        verify(f"v2.{body}.{signature}")


@pytest.mark.parametrize("length", [1, 31, 33, 64])
def test_wrong_decoded_signature_length(length):
    version, body, _ = token(payload()).split(".")
    with pytest.raises(BootstrapAuthorizationError):
        verify(f"{version}.{body}.{encode(bytes(length))}")


def test_noncanonical_base64url_signature():
    value = token(payload())
    version, body, signature = value.split(".")
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    altered = signature[:-1] + alphabet[alphabet.index(signature[-1]) ^ 1]
    assert base64.urlsafe_b64decode(signature + "=") == base64.urlsafe_b64decode(altered + "=")
    with pytest.raises(BootstrapAuthorizationError):
        verify(f"{version}.{body}.{altered}")


@pytest.mark.parametrize("value", ["v1", "v1.", "v1..", ".abc.def", "v1.abc.", "."])
def test_missing_envelope_components(value):
    with pytest.raises(BootstrapAuthorizationError):
        verify(value)


def test_signed_malformed_json():
    with pytest.raises(BootstrapAuthorizationError):
        verify(sign(b'{"organization_id":'))


def test_signed_canonical_missing_field():
    data = payload()
    del data["nonce"]
    with pytest.raises(BootstrapAuthorizationError):
        verify(token(data))


def test_signed_canonical_unexpected_field():
    with pytest.raises(BootstrapAuthorizationError):
        verify(token({**payload(), "unexpected": 1}))


def test_signed_duplicate_key():
    raw = json.dumps(payload(), sort_keys=True, separators=(",", ":"))
    raw = raw.replace('"organization_id":1', '"organization_id":1,"organization_id":1')
    with pytest.raises(BootstrapAuthorizationError):
        verify(sign(raw.encode("ascii")))


@pytest.mark.parametrize("field", ["organization_id", "actor_user_id", "target_membership_id"])
def test_float_ids_rejected(field):
    data = payload()
    data[field] = float(data[field])
    with pytest.raises(BootstrapAuthorizationError):
        verify(token(data))


@pytest.mark.parametrize("field", ["issued_at", "expires_at"])
@pytest.mark.parametrize("value", [None, 1, True, [], {}])
def test_timestamp_types_rejected(field, value):
    with pytest.raises(BootstrapAuthorizationError):
        verify(token({**payload(), field: value}))


def test_strictly_after_expiration_rejected():
    with pytest.raises(BootstrapAuthorizationError):
        verify(token(payload()), at=NOW + timedelta(minutes=5, microseconds=1))


def test_decision_time_is_required():
    with pytest.raises(TypeError):
        verify_owner_bootstrap_authorization(
            token(payload()), organization_id=1, actor_user_id=2,
            target_membership_id=3, verification_key=KEY,
        )
    with pytest.raises(BootstrapAuthorizationError):
        verify(token(payload()), at=None)


def test_non_utc_decision_time_and_immutable_result():
    from dataclasses import FrozenInstanceError

    result = verify(token(payload()), at=NOW.astimezone(timezone(timedelta(hours=4))))
    assert result.issued_at.tzinfo == timezone.utc
    assert result.expires_at.tzinfo == timezone.utc
    with pytest.raises(FrozenInstanceError):
        result.organization_id = 42


def test_sanitized_exception_and_result_representation():
    import traceback

    value = sign(b'{"secret-marker":')
    try:
        verify(value)
    except BootstrapAuthorizationError as error:
        assert str(error) == "Invalid bootstrap authorization."
        assert error.__cause__ is None
        assert error.__suppress_context__
        formatted = "".join(traceback.format_exception(error))
        for sensitive in (value, KEY.decode(), payload()["nonce"], value.split(".")[2]):
            assert sensitive not in formatted
    else:
        pytest.fail("Malformed JSON was accepted.")
    valid = token(payload())
    result = verify(valid)
    for sensitive in (valid, KEY.decode(), payload()["nonce"], valid.split(".")[2]):
        assert sensitive not in repr(result)
