#!/usr/bin/env python3
"""Fetch the device list from a VTech cloud account for the MyVTech Baby **Plus** family (RM5766V2).

Unlike the Pro helper (vtech_cloud_credentials_pro.py), the Plus cloud uses a different `vtbm01` backend.
The full authenticated flow is implemented: sign-in, emailed 2FA (when the account asks for it), register a
freshly generated RSA public key, and then **sign every request** with `x-request-signature` to reach
`GET /api/v1/oauth/token` and the device list (protocol:
docs/vtech-lan-kit/docs/06-cloud-credentials-plus.md).

What is NOT yet confirmed is only the **shape of a populated device record** — whether the AV password is
returned in clear or encrypted — because confirming it needs an account with a camera currently paired. So
the tool prints a **masked report**: recursive field names, types, lengths, and the A/a/9 shape of every
value — safe to paste for inspection, with no credential values in it. `--reveal-secrets` adds the raw
device list and the generated RSA private key, for actually locating/decrypting the credentials.

    python3 vtech_cloud_credentials_plus.py --region eu [--email EMAIL] [--no-register] [--reveal-secrets]

Request signing (protocol: docs/vtech-lan-kit/docs/06-cloud-credentials-plus.md): the signed value is a
canonical JSON of the request — keys sorted recursively, compact separators, a fixed five-key `header`
subset — hashed SHA-256 and signed RSA-2048 PKCS#1 v1.5, base64 into `x-request-signature`. No secret
pepper; it verifies against the key registered for this `x-mobile-notification-id`.

Python 3.10 or later, standard library only. The account password is read from VTECH_PASSWORD or prompted
for; it is never a command-line argument. The emailed 2FA code is read from VTECH_CODE or prompted for.

By default the tool registers a generated RSA public key (`PUT /api/v1/account/key/pass`) so it can sign.
The key is stored **per `x-mobile-notification-id`**, and this tool uses its own stable id (distinct from
the app's), so registering writes only this client's key — it does NOT change the app's key or disturb a
signed-in handset. Pass `--no-register` to skip it (sign-in + 2FA only; the tool then stops before
oauth/token, which only answers a signed request). `--reveal-secrets` additionally prints the raw device
list and the generated RSA private key; that output contains secrets and must not be shared.

Environment: VTECH_EMAIL, VTECH_PASSWORD, VTECH_CODE, VTECH_REGION, VTECH_NOTIFICATION_ID, VTECH_DEVICE_TOKEN.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import gzip
import hashlib
import hmac
import http.cookiejar
import json
import math
import os
import re
import secrets
import ssl
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable, Sequence
from typing import Any

USER_AGENT = "Dart/3.13 (dart:io)"
MERCHANT_ID = "VTBM01"
DEVICE_MODEL = "creds-helper"
TIMEOUT_S = 30

# The x-mobile-notification-id is 16 hex chars (8 bytes). Like the Pro helper's device id, keep it
# stable per computer+account (an HMAC keyed by the machine id) so repeat runs reuse one trusted-device
# entry instead of adding a new one each time.
_MACHINE_ID_PATHS = ("/etc/machine-id", "/var/lib/dbus/machine-id")
_DEVICE_SALT = b"vtech-baby-plus-creds-helper/v1"
# The `token` field is a short (6-char) mixed-case alphanumeric value; what it encodes and whether
# the server validates it are not known. A random value of the same shape is our best guess.
_TOKEN_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789"
_TOKEN_LEN = 6


class CloudError(Exception):
    """A failed step, with a message for the user."""


def api_base(region: str) -> str:
    return f"https://vtbm01-{region}-api.vtech.com"


# ── Per-install identity ──────────────────────────────────────────────────────
def machine_secret() -> bytes | None:
    """This computer's install id (systemd machine-id, macOS IOPlatformUUID, Windows MachineGuid), or None.
    Used only as an HMAC key, never sent."""
    value = ""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                value = str(winreg.QueryValueEx(key, "MachineGuid")[0])
        except OSError:
            pass
    elif sys.platform == "darwin":
        try:
            out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True,
                                 text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        m = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
        value = m.group(1) if m else ""
    else:
        for path in _MACHINE_ID_PATHS:
            try:
                with open(path, encoding="ascii") as f:
                    value = f.read().strip()
            except (OSError, ValueError):
                continue
            if value:
                break
    value = value.strip()
    if not value.strip("0-") or value == "uninitialized":
        return None
    return value.encode()


def device_notification_id(email: str, secret: bytes) -> str:
    """A stable 16-hex x-mobile-notification-id for an account, keyed by `secret` (the machine id), so it is
    the same on every run on this computer and can't be derived from the email alone."""
    e = unicodedata.normalize("NFC", email).strip().casefold()
    return hmac.new(secret, _DEVICE_SALT + b"\0" + e.encode(), hashlib.sha256).hexdigest()[:16]


# ── Masking (same A/a/9 shape as vtech_lan/report.py) ─────────────────────────
def mask_str(s: str) -> str:
    """A field's shape: upper-case letters as A, lower-case as a, digits as 9, other printable kept;
    any non-printable byte -> length only."""
    b = s.encode("utf-8", "surrogatepass")
    if not all(0x20 <= c <= 0x7E for c in b):
        return f"<{len(b)} bytes binary>"
    return "".join("A" if 65 <= c <= 90 else "a" if 97 <= c <= 122 else "9" if 48 <= c <= 57 else chr(c)
                   for c in b)


# A dict key is kept verbatim only if it looks like a field name; otherwise it is a value (e.g. a UID used
# as a key) and must be masked too, or the "safe to share" report leaks it.
_FIELD_NAME = re.compile(r"[a-z][A-Za-z_]{0,39}")
_FIELD_NAME_ALLOW: frozenset[str] = frozenset()   # known field names with digits/caps; none confirmed yet


def _mask_key(k: Any, used: dict[str, int]) -> str:
    if isinstance(k, str) and (_FIELD_NAME.fullmatch(k) or k in _FIELD_NAME_ALLOW):
        name = k
    else:
        name = f"<key[{len(str(k))}]:{mask_str(str(k))}>"
    used[name] = used.get(name, 0) + 1
    return name if used[name] == 1 else f"{name}#{used[name]}"   # number duplicate masked keys


def masked(obj: Any) -> Any:
    """A structure-preserving, value-free view: every scalar replaced by its type/length/shape, and dict
    keys that aren't plain field names masked as well (an unknown record may key by UID)."""
    if isinstance(obj, dict):
        used: dict[str, int] = {}
        return {_mask_key(k, used): masked(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [masked(x) for x in obj]
    if isinstance(obj, bool):
        return "bool"
    if isinstance(obj, int):
        return f"int[{len(str(abs(obj)))}d]"
    if isinstance(obj, float):
        return "float"
    if obj is None:
        return "null"
    s = str(obj)
    return f"str[{len(s)}]:{mask_str(s)}"


# ── Minimal RSA-2048 keygen + DER/PEM (standard library only) ─────────────────
_SMALL_PRIMES = [p for p in range(3, 1000, 2)
                 if all(p % d for d in range(3, int(p**0.5) + 1, 2))]


def _is_prime(n: int, rounds: int = 40) -> bool:
    if n < 2:
        return False
    for p in (2, *_SMALL_PRIMES):
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):                       # Miller–Rabin
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _random_prime(bits: int) -> int:
    while True:
        n = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_prime(n):
            return n


def generate_rsa(bits: int = 2048) -> dict[str, int]:
    """A fresh RSA keypair as integer components (n, e, d, p, q, dp, dq, qinv)."""
    e = 65537
    while True:
        p, q = _random_prime(bits // 2), _random_prime(bits - bits // 2)
        if p == q:
            continue
        if p < q:
            p, q = q, p
        n = p * q
        if n.bit_length() != bits:
            continue
        phi = (p - 1) * (q - 1)
        if math.gcd(e, phi) != 1:
            continue
        d = pow(e, -1, phi)
        return {"n": n, "e": e, "d": d, "p": p, "q": q,
                "dp": d % (p - 1), "dq": d % (q - 1), "qinv": pow(q, -1, p)}


def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag: int, val: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(val)) + val


def _int(x: int) -> bytes:
    return _tlv(0x02, x.to_bytes(x.bit_length() // 8 + 1, "big"))   # leading 0x00 keeps it positive


def _seq(*parts: bytes) -> bytes:
    return _tlv(0x30, b"".join(parts))


_RSA_ALG = _seq(bytes.fromhex("06092a864886f70d010101"), b"\x05\x00")   # rsaEncryption + NULL


def _pem(label: str, der: bytes) -> str:
    b = base64.b64encode(der).decode()
    lines = "\n".join(b[i:i + 64] for i in range(0, len(b), 64))
    return f"-----BEGIN {label}-----\n{lines}\n-----END {label}-----\n"


def public_key_pem(k: dict[str, int]) -> str:
    rsa_pub = _seq(_int(k["n"]), _int(k["e"]))
    spki = _seq(_RSA_ALG, _tlv(0x03, b"\x00" + rsa_pub))           # SPKI BIT STRING
    return _pem("PUBLIC KEY", spki)


def private_key_pem(k: dict[str, int]) -> str:
    rsa_priv = _seq(_int(0), _int(k["n"]), _int(k["e"]), _int(k["d"]), _int(k["p"]),
                    _int(k["q"]), _int(k["dp"]), _int(k["dq"]), _int(k["qinv"]))
    pkcs8 = _seq(_int(0), _RSA_ALG, _tlv(0x04, rsa_priv))          # PKCS#8 OCTET STRING
    return _pem("PRIVATE KEY", pkcs8)


# ── Request signing (x-request-signature) ─────────────────────────────────────
# The signed value is a canonical JSON of the request — keys sorted recursively, compact separators, a fixed
# 5-key header subset — hashed SHA-256 and signed RSA-2048 PKCS#1 v1.5, base64'd into the x-request-signature
# header. There is no secret pepper; the signature verifies against the key registered for this
# x-mobile-notification-id.
# Protocol: docs/vtech-lan-kit/docs/06-cloud-credentials-plus.md.
_SHA256_DIGESTINFO = bytes.fromhex("3031300d060960864801650304020105000420")


def canonical_signing_string(method: str, host: str, path: str, header: dict[str, str],
                             body: Any | None) -> str:
    """The exact byte string the Plus cloud signs for one request."""
    obj: dict[str, Any] = {"endpoint": path, "header": header, "host": host, "method": method}
    if body is not None:
        obj["body"] = body
    # ensure_ascii=False so non-ASCII stays raw UTF-8 (not \u-escaped); the server rebuilds the same bytes
    # from the request, so an escaped body would fail to verify.
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sign_request(key: dict[str, int], message: bytes) -> str:
    """RSA-2048 PKCS#1 v1.5 signature over SHA-256(message), base64 — the x-request-signature value."""
    digest_info = _SHA256_DIGESTINFO + hashlib.sha256(message).digest()
    k = (key["n"].bit_length() + 7) // 8
    em = b"\x00\x01" + b"\xff" * (k - len(digest_info) - 3) + b"\x00" + digest_info
    m = int.from_bytes(em, "big")
    # sign via CRT (we hold p, q, dp, dq, qinv)
    m1, m2 = pow(m, key["dp"], key["p"]), pow(m, key["dq"], key["q"])
    sig = (m2 + ((key["qinv"] * (m1 - m2)) % key["p"]) * key["q"])
    return base64.b64encode(sig.to_bytes(k, "big")).decode()


# ── HTTP (cookie jar: the 2FA challenge is carried by the session cookie) ─────
Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, bytes]]


def make_transport() -> Transport:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        urllib.request.HTTPCookieProcessor(jar))

    def transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes]:
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        host = url.split("/")[2]
        try:
            try:
                with opener.open(req, timeout=TIMEOUT_S) as resp:
                    status, raw = resp.status, resp.read()
            except urllib.error.HTTPError as err:
                status, raw = err.code, err.read()
            return status, gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        except (urllib.error.URLError, OSError) as err:
            raise CloudError(f"can't reach {host}: {getattr(err, 'reason', err)}") from None
        except (EOFError, zlib.error) as err:
            raise CloudError(f"bad response from {host}: {err}") from None

    return transport


class Client:
    def __init__(self, base: str, notification_id: str, model: str,
                 transport: Transport | None = None, trace: Callable[[str], None] | None = None):
        self._base, self._transport, self._trace = base, transport or make_transport(), trace
        self._headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip",
                         "x-merchant-id": MERCHANT_ID, "x-mobile-os": f"Android,{model}",
                         "x-mobile-notification-id": notification_id}
        self._bearer: str | None = None
        self._rsa: dict[str, int] | None = None   # once set, every request carries an x-request-signature

    def set_bearer(self, token: str) -> None:
        self._bearer = token

    def set_rsa_key(self, key: dict[str, int]) -> None:
        self._rsa = key

    def call(self, step: str, method: str, path: str, body: dict[str, Any] | None = None,
             ok: tuple[int, ...] = (200,)) -> tuple[int, dict[str, Any]]:
        url = self._base + path
        h = dict(self._headers)
        h["x-request-timestamp"] = str(int(time.time() * 1000))
        # Content-Type is part of the signed header subset, so it is sent on every request (even bodyless
        # GETs) — the server rebuilds the same canonical string from the request to verify the signature.
        h["Content-Type"] = "application/json; charset=utf-8"
        if self._bearer:
            h["authorization"] = f"Bearer {self._bearer}"
        data = json.dumps(body).encode() if body is not None else None
        if self._rsa is not None:
            signed_header = {
                "content-type": h["Content-Type"],
                "x-merchant-id": h["x-merchant-id"],
                "x-mobile-notification-id": h["x-mobile-notification-id"],
                "x-mobile-os": h["x-mobile-os"],
                "x-request-timestamp": h["x-request-timestamp"],
            }
            message = canonical_signing_string(method, self._base, path, signed_header, body)
            h["x-request-signature"] = sign_request(self._rsa, message.encode())
        if self._trace:   # mask every value — response field names are unknown, so key-based redaction leaks
            self._trace(f">>> {method} {path} {json.dumps(masked(body)) if body is not None else ''}")
        status, raw = self._transport(method, url, h, data)
        try:
            out = json.loads(raw) if raw.strip() else {}
        except ValueError:
            out = {"_text": raw[:300].decode("latin1")}
        if not isinstance(out, dict):
            out = {"_value": out}
        if self._trace:
            self._trace(f"<<< HTTP {status} {json.dumps(masked(out))[:1000]}")
        if status not in ok:
            raise CloudError(f"{step} failed: HTTP {status} {_message(out)}".rstrip())
        return status, out


def _message(body: dict[str, Any]) -> str:
    for k in ("message", "error_description", "error", "detail", "_text"):
        if body.get(k):
            return f"({body[k]})"
    return ""


def _require(step: str, status: int, body: dict[str, Any]) -> None:
    """A step is good only on HTTP 200 with success=true; a 400/401 (or a 200 {"success": false}) fails.
    (The error body for a wrong code or password has no `success` key, so checking `is False` isn't enough.)"""
    if status != 200 or body.get("success") is not True:
        raise CloudError(f"{step} failed: HTTP {status} {_message(body)}".rstrip())


# ── The flow (06-cloud-credentials-plus.md, "The login + fetch sequence") ─────
def run_flow(email: str, password: str, ask_code: Callable[[], str], *, region: str,
             notification_id: str, device_token: str, register: bool, out: dict[str, Any] | None = None,
             client: Client | None = None, say: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    client = client or Client(api_base(region), notification_id, DEVICE_MODEL)
    out = {} if out is None else out        # filled as we go, so a caller can recover a key after a failure
    out["registered"], out["rsa_key"] = False, None

    # 1. sign in -> email 2FA challenge
    status, signin = client.call("sign-in", "POST", "/api/v1/account/signin",
                                 {"token": device_token, "email": email, "password": password},
                                 ok=(200, 400, 401, 403))
    _require("sign-in (wrong email or password?)", status, signin)

    # 2. verify the emailed code (carried on the same cookie jar)
    if signin.get("verification_email_require"):
        say("A verification code was emailed to the account; the Plus cloud asked for it on this sign-in.")
        code = ask_code().strip()
        if not code:
            raise CloudError("no verification code given")
        status, verify = client.call("verify", "POST", "/api/v1/account/verify/account-signin",
                                     {"verification_code": code}, ok=(200, 400))
        _require("verify (wrong or expired code?)", status, verify)

    # 3. register a freshly minted RSA public key. Every request from oauth/token (step 4) on must carry an
    #    x-request-signature (RSA-2048 PKCS#1 v1.5 over SHA-256 of a canonical JSON of the request;
    #    06-cloud-credentials-plus.md), verified against this key. The key is stored in `out`
    #    before the PUT so a later failure doesn't lose it. Keys are per-notification-id, so this writes only
    #    this client's own device key and does not affect the app's.
    if register:
        out["rsa_key"] = generate_rsa()
        status, reg = client.call("key registration", "PUT", "/api/v1/account/key/pass",
                                  {"token": device_token, "public_key": public_key_pem(out["rsa_key"]).strip()},
                                  ok=(200, 400, 401))
        _require("key registration", status, reg)
        out["registered"] = True
        client.set_rsa_key(out["rsa_key"])   # sign every request from here on
        say("Registered a generated RSA public key for this client's own device id (the app's key is separate).")
    else:
        # oauth/token is the first signed request; without a registered key it can only 401. Stop here
        # rather than march into a guaranteed failure that would look like a signing bug.
        say("Sign-in and 2FA complete. --no-register was given, so no key was registered and requests are "
            "not signed; stopping before oauth/token (which the server answers only to a signed request).")
        return out

    # 4. bearer token (signed). Without a registered key + valid signature the server answers
    #    401 "signature not found"; sign-in and 2FA alone are not enough to get here.
    status, tok = client.call("oauth token", "GET", "/api/v1/oauth/token", ok=(200, 401))
    if status == 401:
        raise CloudError(f"oauth token: HTTP 401 {_message(tok)} — the request signature was not accepted "
                         "(key registration or x-request-signature construction is wrong)")
    bearer = tok.get("access_token")
    if not isinstance(bearer, str) or not bearer:
        raise CloudError("no access token returned")
    client.set_bearer(bearer)

    # 5. device list (signed; raw schema not confirmed)
    _, devices = client.call("device list", "GET", "/api/v1/account/device/")
    out["devices"] = devices
    return out


# ── Reports ───────────────────────────────────────────────────────────────────
_NEXT_STEPS = [
    "If the masked device list is empty, no cameras are paired on the account; pair one and re-run.",
    "Identify which masked field is the 20-char UID (letters+digits), which is the 'admin' account, and "
    "which is the AV password.",
    "If a candidate AV-password field is a long base64/binary shape rather than ~8 printable characters, it "
    "is probably encrypted to the registered public key; re-run with --reveal-secrets to get the raw value "
    "and the RSA private key, then base64-decode and RSA-decrypt it (try OAEP SHA-1, OAEP SHA-256, then "
    "PKCS#1 v1.5).",
    "Once the AV password is known, authKey = derive_authkey(av_password) (vtech_cloud_credentials_pro.py / "
    "05-provisioning.md); whether that holds for the Plus family is not confirmed.",
    "Report field NAMES, lengths, masked shapes, and which decryption scheme worked — never the credential "
    "values themselves.",
]


def masked_report(flow: dict[str, Any]) -> dict[str, Any]:
    """Safe to paste: structure of the device list by shape only, no values, no secrets."""
    if "devices" not in flow:
        # --no-register stops after 2FA, before oauth/token, so no device list is fetched.
        return {
            "status": "signed-in-no-register",
            "protocol": "docs/vtech-lan-kit/docs/06-cloud-credentials-plus.md",
            "note": "sign-in and 2FA completed; --no-register was given, so no key was registered and the "
                    "flow stopped before oauth/token. No device list was fetched.",
            "public_key_registered": False,
        }
    return {
        "status": "device-list-fetched",
        "protocol": "docs/vtech-lan-kit/docs/06-cloud-credentials-plus.md",
        "note": "authenticated flow complete (signed requests reach the device list); only the populated "
                "device-record format and whether the AV password is encrypted are not yet confirmed. "
                "This report is masked (A/a/9 shapes, no values) and safe to share. Pass --reveal-secrets "
                "for the raw data and a private key, which are NOT safe to share.",
        "public_key_registered": flow.get("registered", False),
        "device_list_response_masked": masked(flow.get("devices")),
        "next_steps_for_agent": _NEXT_STEPS,
    }


def secret_report(flow: dict[str, Any]) -> dict[str, Any]:
    """Raw device list (if fetched) + the generated private key. Contains secrets; do not share."""
    out: dict[str, Any] = {}
    if "devices" in flow:
        out["device_list_response_raw"] = flow["devices"]
    if flow.get("rsa_key") is not None:
        out["rsa_private_key_pkcs8_pem"] = private_key_pem(flow["rsa_key"])
        out["rsa_public_key_spki_pem"] = public_key_pem(flow["rsa_key"])
    return out


def main(argv: Sequence[str] | None = None, transport: Transport | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fetch and report the device list from a MyVTech Baby Plus "
                                             "cloud account (full signed login; device-record format still "
                                             "being characterised, so output is a masked report).")
    ap.add_argument("--region", default=os.environ.get("VTECH_REGION"),
                    help="account region shard, e.g. eu or us (no default; prompted if unset)")
    ap.add_argument("--email", help="account email (default: $VTECH_EMAIL, else prompted)")
    ap.add_argument("--no-register", action="store_false", dest="register",
                    help="skip key registration and request signing (sign-in + 2FA only; stops before "
                         "oauth/token, which only answers a signed request). By default a fresh key is "
                         "registered so requests can be signed.")
    ap.add_argument("--reveal-secrets", action="store_true",
                    help="also print the raw device list and the RSA private key (NOT safe to share)")
    ap.add_argument("--trace", action="store_true", help="show each request and response, every value masked")
    a = ap.parse_args(argv)

    def say(msg: str) -> None:
        print(msg, file=sys.stderr)

    if a.register:
        say("note: this registers a generated RSA public key for this client's own device id (not the app's) "
            "so requests can be signed. Pass --no-register to skip it and stop after 2FA; pass "
            "--reveal-secrets to keep the generated private key.")

    def ask(prompt: str, secret: bool = False) -> str:
        if not sys.stdin.isatty():
            raise CloudError(f"{prompt.rstrip(': ')} needed: set it in the environment (see --help)")
        if secret:
            return getpass.getpass(prompt)
        print(prompt, end="", file=sys.stderr, flush=True)
        return input()

    out: dict[str, Any] = {}
    try:
        region = (a.region or ask("Account region (eu, us, ...): ")).strip()
        if not region:
            raise CloudError("a region is required (e.g. --region us)")
        email = (a.email or os.environ.get("VTECH_EMAIL") or ask("VTech account email: ")).strip()
        password = os.environ.get("VTECH_PASSWORD") or ask("Password: ", secret=True)
        notification_id = os.environ.get("VTECH_NOTIFICATION_ID")
        if not notification_id:
            secret = machine_secret()
            if secret is None:
                say("No machine id on this computer, so a new device id is used each run (another "
                    "trusted-device entry per run). Set VTECH_NOTIFICATION_ID to a fixed 16-hex id to avoid this.")
                secret = secrets.token_bytes(32)
            notification_id = device_notification_id(email, secret)
        # The `token` field's meaning is unknown; a random value of that shape is a guess (override
        # with VTECH_DEVICE_TOKEN if it turns out to be a specific/static value).
        device_token = os.environ.get("VTECH_DEVICE_TOKEN") or \
            "".join(secrets.choice(_TOKEN_ALPHABET) for _ in range(_TOKEN_LEN))
        client = Client(api_base(region), notification_id, DEVICE_MODEL, transport,
                        trace=say if a.trace else None)
        run_flow(email, password,
                 lambda: os.environ.get("VTECH_CODE") or ask("Verification code from the email: "),
                 region=region, notification_id=notification_id, device_token=device_token,
                 register=a.register, out=out, client=client, say=say)
    except CloudError as err:
        say(f"error: {err}")
        # A key is generated before the registration PUT, so after a failure it may or may not have reached
        # the server. Surface it (with --reveal-secrets) either way, but say which case it is.
        if a.reveal_secrets and out.get("rsa_key") is not None:
            if out.get("registered"):
                say("--- a key was registered before this failure; printing it so it isn't lost ---")
            else:
                say("--- a key was generated but the registration call did not clearly succeed; it may or "
                    "may not be on the account. Printing it so it isn't lost ---")
            print(json.dumps(secret_report(out), indent=2))
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130

    print(json.dumps(masked_report(out), indent=2))
    if a.reveal_secrets:
        say("--- below contains secrets; do not share ---")
        print(json.dumps(secret_report(out), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
