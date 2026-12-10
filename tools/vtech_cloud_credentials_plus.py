#!/usr/bin/env python3
"""Reach the device list on a VTech cloud account for the MyVTech Baby **Plus** family (RM5766V2).

Unlike the Pro helper (vtech_cloud_credentials_pro.py), the Plus cloud flow is only partially mapped:
the login, 2FA, token and device-list endpoints are known, but the shape of a populated device record —
and whether the AV password is returned encrypted — has not been observed (protocol:
docs/vtech-lan-kit/docs/06-cloud-credentials-plus.md). So this tool does **not** print finished
credentials. It logs in, registers a freshly generated RSA public key the way the app does, fetches the
device list, and prints an **agent report**: the raw device payload, the account record, and the matching
RSA **private** key, so a follow-up step (or an AI agent) can locate the UID / AV password and, if the
record is encrypted, decrypt it with the private key.

    python3 vtech_cloud_credentials_plus.py [--region eu] [--email EMAIL] [--no-register] [--trace]

Python 3.10 or later, standard library only. Nothing is written to disk. The account password is read from
VTECH_PASSWORD or prompted for; it is never a command-line argument. The emailed 2FA code is read from
VTECH_CODE or prompted for — the Plus cloud asks for it on every sign-in.

Side effect: registering a public key (--register, the default) MUTATES the account's stored key, the same
PUT the app issues on each login. Run it only against your own account. Pass --no-register to skip it (then
any encrypted device fields will be bound to the app's key, not ours, and won't be decryptable here).

Environment: VTECH_EMAIL, VTECH_PASSWORD, VTECH_CODE, VTECH_REGION, VTECH_NOTIFICATION_ID (the per-install
x-mobile-notification-id; a random one is used if unset), VTECH_DEVICE_TOKEN (the sign-in `token` field).
"""
from __future__ import annotations

import argparse
import base64
import getpass
import gzip
import http.cookiejar
import json
import math
import os
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable, Sequence
from typing import Any

USER_AGENT = "Dart/3.13 (dart:io)"
MERCHANT_ID = "VTBM01"
DEVICE_MODEL = "creds-helper"
TIMEOUT_S = 30


class CloudError(Exception):
    """A failed step, with a message for the user."""


def api_base(region: str) -> str:
    return f"https://vtbm01-{region}-api.vtech.com"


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
    """SubjectPublicKeyInfo PEM — the form the app PUTs to /account/key/pass."""
    rsa_pub = _seq(_int(k["n"]), _int(k["e"]))
    spki = _seq(_RSA_ALG, _tlv(0x03, b"\x00" + rsa_pub))           # BIT STRING
    return _pem("PUBLIC KEY", spki)


def private_key_pem(k: dict[str, int]) -> str:
    """PKCS#8 PEM — so an agent can load the private key in any library."""
    rsa_priv = _seq(_int(0), _int(k["n"]), _int(k["e"]), _int(k["d"]), _int(k["p"]),
                    _int(k["q"]), _int(k["dp"]), _int(k["dq"]), _int(k["qinv"]))
    pkcs8 = _seq(_int(0), _RSA_ALG, _tlv(0x04, rsa_priv))          # OCTET STRING
    return _pem("PRIVATE KEY", pkcs8)


# ── HTTP (cookie jar: the 2FA challenge is carried by the WAF session cookie) ──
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


_SECRET_KEYS = {"password", "access_token", "refresh_token", "token", "verification_code",
                "public_key", "authorization"}


def _redact(o: Any) -> Any:
    if isinstance(o, dict):
        return {k: "<redacted>" if k.lower() in _SECRET_KEYS else _redact(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_redact(x) for x in o]
    return o


class Client:
    def __init__(self, base: str, notification_id: str, model: str,
                 transport: Transport | None = None, trace: Callable[[str], None] | None = None):
        self._base, self._transport, self._trace = base, transport or make_transport(), trace
        self._headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip",
                         "x-merchant-id": MERCHANT_ID, "x-mobile-os": f"Android,{model}",
                         "x-mobile-notification-id": notification_id}
        self._bearer: str | None = None

    def set_bearer(self, token: str) -> None:
        self._bearer = token

    def call(self, step: str, method: str, path: str, body: dict[str, Any] | None = None,
             ok: tuple[int, ...] = (200,)) -> tuple[int, dict[str, Any]]:
        url = self._base + path
        h = dict(self._headers)
        h["x-request-timestamp"] = str(int(time.time() * 1000))
        if self._bearer:
            h["authorization"] = f"Bearer {self._bearer}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json; charset=utf-8"
        if self._trace:
            self._trace(f">>> {method} {path} {json.dumps(_redact(body)) if body is not None else ''}")
        status, raw = self._transport(method, url, h, data)
        try:
            out = json.loads(raw) if raw.strip() else {}
        except ValueError:
            out = {"_text": raw[:300].decode("latin1")}
        if not isinstance(out, dict):
            out = {"_value": out}
        if self._trace:
            self._trace(f"<<< HTTP {status} {json.dumps(_redact(out))[:1000]}")
        if status not in ok:
            raise CloudError(f"{step} failed: HTTP {status} {_message(out)}".rstrip())
        return status, out


def _message(body: dict[str, Any]) -> str:
    for k in ("message", "error_description", "error", "detail", "_text"):
        if body.get(k):
            return f"({body[k]})"
    return ""


# ── The flow (06-cloud-credentials-plus.md, "The login + fetch sequence") ─────
def run_flow(email: str, password: str, ask_code: Callable[[], str], *, region: str,
             notification_id: str, device_token: str, register: bool,
             client: Client | None = None, say: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    client = client or Client(api_base(region), notification_id, DEVICE_MODEL)

    # 1. sign in -> email 2FA challenge
    _, signin = client.call("sign-in", "POST", "/api/v1/account/signin",
                            {"token": device_token, "email": email, "password": password},
                            ok=(200, 400, 401, 403))
    if not signin.get("success"):
        raise CloudError(f"sign-in refused, wrong password? {_message(signin)}".rstrip())

    # 2. verify the emailed code (carried on the same cookie jar)
    if signin.get("verification_email_require"):
        say("VTech has emailed a verification code to the account. The Plus cloud asks for it every sign-in.")
        code = ask_code().strip()
        if not code:
            raise CloudError("no verification code given")
        _, verify = client.call("verify", "POST", "/api/v1/account/verify/account-signin",
                                {"verification_code": code}, ok=(200, 400))
        if not verify.get("success"):
            raise CloudError(f"verification refused: {_message(verify)}".rstrip())
        say("Verified.")

    # 3. bearer token
    _, tok = client.call("token", "GET", "/api/v1/oauth/token")
    bearer = tok.get("access_token")
    if not isinstance(bearer, str) or not bearer:
        raise CloudError("no access token returned")
    client.set_bearer(bearer)

    # 4. register our RSA public key (the app does this before fetching devices)
    key = generate_rsa()
    if register:
        client.call("key registration", "PUT", "/api/v1/account/key/pass",
                    {"token": device_token, "public_key": public_key_pem(key).strip()})
        say("Registered a freshly generated RSA public key on the account (mutates the account's stored key).")
    else:
        say("Skipping key registration (--no-register): encrypted device fields will not be decryptable here.")

    # 5. account record + device list (raw; schema unknown)
    _, account = client.call("account", "GET", "/api/v1/account", ok=(200, 404))
    _, devices = client.call("device list", "GET", "/api/v1/account/device/", ok=(200, 404))

    return {"bearer_token": bearer, "rsa_key": key, "registered_public_key": register,
            "account": account, "devices": devices}


# ── Agent report ──────────────────────────────────────────────────────────────
def agent_report(flow: dict[str, Any]) -> dict[str, Any]:
    key = flow["rsa_key"]
    devices = flow["devices"].get("devices") if isinstance(flow["devices"], dict) else flow["devices"]
    return {
        "status": "reached-device-list",
        "protocol": "docs/vtech-lan-kit/docs/06-cloud-credentials-plus.md",
        "spec_confidence": "login/2FA/token/key/device endpoints observed; device-record shape and "
                           "AV-password encryption UNKNOWN",
        "devices_raw": devices,
        "account_raw": flow["account"],
        "rsa_private_key_pkcs8_pem": private_key_pem(key),
        "rsa_public_key_spki_pem": public_key_pem(key),
        "rsa_public_key_registered": flow["registered_public_key"],
        "bearer_token": flow["bearer_token"],
        "next_steps_for_agent": [
            "If devices_raw is empty, the account has no paired cameras; pair one in the app and re-run.",
            "Locate each camera's UID (20 chars), AV account ('admin'), and AV password in a device entry.",
            "If a field looks base64/binary rather than a plain 8-char password, it is probably RSA-encrypted "
            "to the registered key: base64-decode it and RSA-decrypt with rsa_private_key_pkcs8_pem. Try "
            "OAEP (SHA-1 and SHA-256) first, then PKCS#1 v1.5.",
            "Once the plaintext AV password is known, authKey = derive_authkey(av_password) from "
            "vtech_cloud_credentials_pro.py / 05-provisioning.md (UNVERIFIED for the Plus family).",
            "Report the resolved {uid, account, av_password} and which decryption scheme worked, so the "
            "spec's [unknown] items can be closed.",
        ],
        "warnings": [
            "rsa_private_key_pkcs8_pem and bearer_token are secrets; do not share externally.",
            "rsa_public_key_registered=true means the account's stored key was overwritten; the official "
            "app re-registers its own on next login.",
        ],
    }


def main(argv: Sequence[str] | None = None, transport: Transport | None = None) -> int:
    ap = argparse.ArgumentParser(description="Reach the device list on a MyVTech Baby Plus cloud account "
                                             "and emit an agent report (login flow only; creds not finished).")
    ap.add_argument("--region", default=os.environ.get("VTECH_REGION", "eu"), help="account region shard (default: eu)")
    ap.add_argument("--email", help="account email (default: $VTECH_EMAIL, else prompted)")
    ap.add_argument("--no-register", action="store_true", help="do not PUT a public key (leaves the account unchanged)")
    ap.add_argument("--trace", action="store_true", help="show each request and response, secrets redacted")
    a = ap.parse_args(argv)

    def ask(prompt: str, secret: bool = False) -> str:
        if not sys.stdin.isatty():
            raise CloudError(f"{prompt.rstrip(': ')} needed: set it in the environment (see --help)")
        if secret:
            return getpass.getpass(prompt)
        print(prompt, end="", file=sys.stderr, flush=True)
        return input()

    def say(msg: str) -> None:
        print(msg, file=sys.stderr)

    try:
        email = (a.email or os.environ.get("VTECH_EMAIL") or ask("VTech account email: ")).strip()
        password = os.environ.get("VTECH_PASSWORD") or ask("Password: ", secret=True)
        notification_id = os.environ.get("VTECH_NOTIFICATION_ID") or secrets.token_hex(8)
        device_token = os.environ.get("VTECH_DEVICE_TOKEN", "")
        client = Client(api_base(a.region), notification_id, DEVICE_MODEL, transport,
                        trace=say if a.trace else None)
        flow = run_flow(email, password,
                        lambda: os.environ.get("VTECH_CODE") or ask("Verification code from the email: "),
                        region=a.region, notification_id=notification_id, device_token=device_token,
                        register=not a.no_register, client=client, say=say)
    except CloudError as err:
        say(f"error: {err}")
        return 1
    except (KeyboardInterrupt, EOFError):
        return 130
    print(json.dumps(agent_report(flow), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
