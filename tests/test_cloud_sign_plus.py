"""Tests the Baby Plus request-signing (x-request-signature) canonical builder and signer.

The signed value is compact, recursively key-sorted JSON of {body?, endpoint, header, host, method}, where
`header` is a fixed five-key subset (docs/vtech-lan-kit/docs/06-cloud-credentials-plus.md). The vectors below
are known-answer tests: each is a request built from SYNTHETIC values (a placeholder notification id, the
tool's own device model, a round timestamp) paired with the SHA-256 of its canonical string, so they pin the
canonical format exactly without carrying any real account identifier. A separate round-trip checks
sign_request() produces a signature the cryptography library accepts for the matching public key."""
import hashlib
import importlib.util
import os

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools", "vtech_cloud_credentials_plus.py")
_spec = importlib.util.spec_from_file_location("vtech_cloud_credentials_plus", _PATH)
plus = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(plus)

_HOST = "https://vtbm01-eu-api.vtech.com"
_NID = "0123456789abcdef"            # synthetic placeholder notification id
_MODEL = plus.DEVICE_MODEL           # the value a real run of this tool actually sends
_TS = "1700000000000"                # round synthetic timestamp


def _header(ts: str) -> dict[str, str]:
    return {
        "content-type": "application/json; charset=utf-8",
        "x-merchant-id": "VTBM01",
        "x-mobile-notification-id": _NID,
        "x-mobile-os": f"Android,{_MODEL}",
        "x-request-timestamp": ts,
    }


# (method, path, timestamp, body, expected SHA-256 of the canonical string) — synthetic known-answer vectors.
_VECTORS = [
    ("PUT", "/api/v1/account", _TS, {"language": "en"},
     "504f33617f5a26e46b4bbe9d1105f741f84687d87fb40b0c3294520aeeeb9c9d"),
    ("GET", "/api/v1/oauth/token", _TS, None,
     "16d8f7f3b43d5e7d7d946866ecfe1f1aa0f3f78219f77ae2de7884418ccfbae3"),
    ("GET", "/api/v1/account", _TS, None,
     "835eaa3df748277c4d97849661e63e2c58fecf6c9bebe88bd705209969c36ba5"),
    ("GET", "/api/v1/subscription/cur-sub-records", _TS, None,
     "eaa25d31803dc5a24ced19c1e65a4a1a62a2d6334daae7176a20c19079943c8d"),
    ("GET", "/api/v1/account/device/", _TS, None,
     "992d61d668a723be2ede3db11bb2a7e58aafca508c66828bbb71a2937e0163ab"),
    ("POST", "/api/v1/subscription/sub-packs-new", _TS,
     {"channel": "GOOGLE", "subscription": {"GOOGLE": []}},
     "b49e36e5ac0697af7674342923412dad511d2504909bccdfcb42bd08b062a2d4"),
]


def test_canonical_matches_known_answers():
    for method, path, ts, body, digest in _VECTORS:
        canonical = plus.canonical_signing_string(method, _HOST, path, _header(ts), body)
        assert hashlib.sha256(canonical.encode()).hexdigest() == digest, f"{method} {path}"


def test_canonical_is_compact_and_sorted():
    c = plus.canonical_signing_string("PUT", _HOST, "/api/v1/account", _header(_TS),
                                      {"language": "en"})
    assert c == ('{"body":{"language":"en"},"endpoint":"/api/v1/account","header":{"content-type":'
                 '"application/json; charset=utf-8","x-merchant-id":"VTBM01","x-mobile-notification-id":'
                 '"0123456789abcdef","x-mobile-os":"Android,creds-helper","x-request-timestamp":'
                 '"1700000000000"},"host":"https://vtbm01-eu-api.vtech.com","method":"PUT"}')


def test_non_ascii_body_is_raw_utf8():
    # non-ASCII stays raw UTF-8 (not \u-escaped) in the canonical, or the signature won't verify.
    c = plus.canonical_signing_string("PUT", _HOST, "/api/v1/account", _header(_TS), {"name": "café"})
    assert '"café"' in c and "\\u" not in c


def test_get_omits_body_key():
    c = plus.canonical_signing_string("GET", _HOST, "/api/v1/account", _header(_TS), None)
    assert '"body"' not in c


def test_sign_request_verifies_against_public_key():
    key = plus.generate_rsa()
    message = b"hello canonical"
    sig = plus.sign_request(key, message)
    pub = serialization.load_pem_public_key(plus.public_key_pem(key).encode())
    import base64
    pub.verify(base64.b64decode(sig), message, padding.PKCS1v15(), hashes.SHA256())  # raises if invalid
