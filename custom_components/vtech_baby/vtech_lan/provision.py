"""Per-camera credentials from the parent unit's pairing QR (docs/vtech-lan-kit/docs/05-provisioning.md).

The QR carries each camera's UID and AV password, and its security mode: an enhanced camera's authKey
is derived from the AV password, a plain camera has none. Reference
implementation: docs/vtech-lan-kit/client/vtech_provision.py (tests check parity with it). Reading the QR
out of a photo is left to the caller: this module takes the text the QR encodes.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# App-wide constants (05-provisioning.md): not per-camera, not rotating.
QR_AES_KEY = bytes.fromhex("853bc0248503eea465877351f3ae6fe1")      # pairing-QR key, VT device type
QR_AES_KEY_LF = bytes.fromhex("7a3bc0248503eea465877351f3ae6fe1")   # pairing-QR key, LF device type
QR_AES_IV = bytes.fromhex("384ce8a20d21a518997189cf62413a0f")       # IV for the VT and LF keys
QR_V3_KEY = bytes.fromhex("71659aeadad337b71d41be70a26e7cfc")       # pairing-QR key, version 3
QR_V3_IV = bytes.fromhex("a09880f6746773359d878f358d88172c")
HKDF_MASTER_KEY = bytes.fromhex("45c9d8785a856d4ee1247d91e094175c")
AV_ACCOUNT = "admin"  # fixed for the RM series
FACTORY_AV_PASSWORD = "26801544"  # the AV password of an unprovisioned camera, and the only one pairing mode takes

QR_VERSION = 0x05             # TLV records, several cameras, enhanced or plain
QR_VERSION_V1 = 0x01          # comma-separated records; every camera plain
QR_VERSIONS_UNTESTED = (0x02, 0x03, 0x04)   # comma-separated records; never seen from a camera, not provisioned
TLV_NAME, TLV_UID, TLV_PWD_PLAIN, TLV_PWD_ENHANCED, TLV_MAC, TLV_MODEL = 2, 3, 4, 5, 7, 8
_BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


class InvalidQr(ValueError):
    """The text is not a pairing QR this module understands."""


class NoCredentials(InvalidQr):
    """The QR lists cameras, but none with both a UID and an AV password."""

    def __init__(self, skipped: list[Skipped], total: int):
        super().__init__(f"no camera in the QR has a UID and an AV password ({len(skipped)} of {total} without)")
        self.skipped, self.total = skipped, total


class UntestedFormat(InvalidQr):
    """A QR version known to exist (2, 3 or 4) but never seen from a camera, so not provisioned. `key` is the
    key that decrypted it to comma-separated records, or None if none did."""

    def __init__(self, version: int, key: str | None, records: int = 0):
        state = f"decrypts with the {key} key, {records} record(s)" if key else "no known key decrypts it"
        super().__init__(f"version-{version} QR ({state}); this format is not supported")
        self.version, self.key, self.records = version, key, records


@dataclass(frozen=True)
class Credentials:
    uid: str
    av_password: str
    authkey: str              # "" for a plain camera
    account: str = AV_ACCOUNT
    name: str = ""
    mac: str = ""
    plain: bool = False       # plain security mode: no authKey, no DTLS


@dataclass(frozen=True)
class Skipped:
    """A camera in the QR that can't be provisioned from it."""
    position: int             # 1-based, in QR order
    label: str                # its model name, else its device name, else ""
    reason: str               # "no_credentials", or "repeated_records" (a type twice under one index)


@dataclass(frozen=True)
class Decoded:
    cameras: list[Credentials]
    skipped: list[Skipped]
    key: str                  # the key that decrypted the QR: VT, LF or v3


def derive_authkey(av_password: str) -> str:
    """authKey = base62 of the first 8 bytes of HKDF-SHA256(salt=master key, IKM=AV password)."""
    prk = hmac.new(HKDF_MASTER_KEY, av_password.encode(), hashlib.sha256).digest()
    okm = hmac.new(prk, b"\x01", hashlib.sha256).digest()
    return "".join(_BASE62[b % 62] for b in okm[:8])


def qr_bytes(text: str) -> bytes:
    """The QR text's bytes: version byte first."""
    try:
        raw = base64.b64decode("".join(text.split()) + "===")
    except (binascii.Error, ValueError) as err:
        raise InvalidQr(f"not base64: {err}") from None
    if not raw:
        raise InvalidQr("empty QR")
    return raw


def key_candidates(version: int) -> list[tuple[bytes, bytes, str]]:
    """The (key, IV, label) pairs to try for a QR version. The QR doesn't say which device type (VT or LF)
    it was made for, so both are tried."""
    if version == 3:
        return [(QR_V3_KEY, QR_V3_IV, "v3")]
    return [(QR_AES_KEY, QR_AES_IV, "VT"), (QR_AES_KEY_LF, QR_AES_IV, "LF")]


def decrypt(ct: bytes, key: bytes = QR_AES_KEY, iv: bytes = QR_AES_IV) -> bytes:
    """The plaintext, with its zero padding to the block size."""
    if not ct or len(ct) % 16:
        raise InvalidQr(f"ciphertext not block-aligned ({len(ct)} bytes)")
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return dec.update(ct) + dec.finalize()


def body(raw: bytes, header: int) -> tuple[bytes, int]:
    """The ciphertext after a `header`-byte header, and the plaintext length the header declares."""
    declared = raw[1] if header == 2 else int.from_bytes(raw[1:3], "big")
    return raw[header:], declared


def _trim(pt: bytes, declared: int) -> bytes:
    """The plaintext cut to its declared length, when that fits."""
    return pt[:declared] if 0 < declared <= len(pt) else pt


def walk_tlv(pt: bytes) -> tuple[list[tuple[int, int, bytes]], bool]:
    """The plaintext's `<camera index><type><len><value>` records, up to the first that doesn't fit (an index
    over 16, a type over 32, or a length past the end), and whether the walk was clean: no such record, and
    only zero bytes after the last one. Type-0 records (the zero padding) are skipped."""
    records: list[tuple[int, int, bytes]] = []
    i = end = 0
    clean = True
    while i + 3 <= len(pt):
        idx, typ, ln = pt[i], pt[i + 1], pt[i + 2]
        if i + 3 + ln > len(pt) or (typ and (idx > 16 or typ > 32)):
            clean = False
            break
        if typ:
            records.append((idx, typ, pt[i + 3:i + 3 + ln]))
            end = i + 3 + ln
        i += 3 + ln
    return records, clean and not any(pt[end:])


def _has_credentials(records: list[tuple[int, int, bytes]]) -> bool:
    return any(f.get(TLV_UID) and (f.get(TLV_PWD_PLAIN) or f.get(TLV_PWD_ENHANCED))
               for _idx, f, _rep in group_tlv(records))


def v5_records(raw: bytes) -> tuple[list[tuple[int, int, bytes]], bool, str] | None:
    """A version-5 QR's TLV records, whether they walked cleanly, and the key that gave them; None if no key
    gives records that carry credentials or walk cleanly. A key whose records carry credentials wins over one
    whose records only walk cleanly; on a tie, the first key."""
    if len(raw) < 3:
        return None
    ct, declared = body(raw, 3)
    best: tuple[tuple[bool, bool], list[tuple[int, int, bytes]], bool, str] | None = None
    for key, iv, label in key_candidates(QR_VERSION):
        try:
            records, clean = walk_tlv(_trim(decrypt(ct, key, iv), declared))
        except InvalidQr:
            return None
        score = (_has_credentials(records), clean)
        if records and any(score) and (best is None or score > best[0]):
            best = (score, records, clean, label)
    return (best[1], best[2], best[3]) if best else None


def group_tlv(records: list[tuple[int, int, bytes]]) -> list[tuple[int, dict[int, bytes], set[int]]]:
    """Records grouped by camera index, in QR order: (index, {type: value}, types seen more than once)."""
    groups: dict[int, tuple[dict[int, bytes], set[int]]] = {}
    for idx, typ, value in records:
        fields, repeated = groups.setdefault(idx, ({}, set()))
        if typ in fields:
            repeated.add(typ)
        fields[typ] = value
    return [(idx, f, r) for idx, (f, r) in groups.items()]


def _label(f: dict[int, bytes]) -> str:
    return (f.get(TLV_MODEL) or f.get(TLV_NAME) or b"").decode("latin1")


def _v5(raw: bytes) -> Decoded:
    """`[0x05][len:2 BE][AES-CBC]`; the plaintext is TLV records grouped by camera index. Type 8 is the
    model name, not a credential: a camera with a UID and a password is provisioned whatever its model."""
    found = v5_records(raw)
    if found is None:
        raise InvalidQr("version-5 QR, but no known key decrypts it to TLV records")
    records, _clean, key = found
    cameras, skipped = [], []
    for pos, (_idx, f, repeated) in enumerate(group_tlv(records), 1):
        if repeated:
            skipped.append(Skipped(pos, _label(f), "repeated_records"))
            continue
        plain = TLV_PWD_PLAIN in f and TLV_PWD_ENHANCED not in f
        pwd = f.get(TLV_PWD_PLAIN if plain else TLV_PWD_ENHANCED)
        if not f.get(TLV_UID) or not pwd:
            skipped.append(Skipped(pos, _label(f), "no_credentials"))
            continue
        pw = pwd.decode("latin1")
        cameras.append(Credentials(
            uid=f[TLV_UID].decode("latin1"), av_password=pw, authkey="" if plain else derive_authkey(pw),
            name=f.get(TLV_NAME, b"").decode("latin1"),
            mac=":".join(f"{b:02x}" for b in f.get(TLV_MAC, b"")), plain=plain))
    return Decoded(cameras, skipped, key)


def _v1_parse(pt: bytes) -> list[Credentials]:
    pt = pt.rstrip(b"\x00")
    try:
        parts = pt.decode("ascii").split(",")
    except UnicodeDecodeError:
        raise InvalidQr("version-1 payload is not ASCII") from None
    if len(parts) < 4 or len(parts) % 4:
        raise InvalidQr("version-1 payload is not four fields per camera")
    cameras = []
    for i in range(0, len(parts), 4):
        _idx, name, uid, token = parts[i:i + 4]
        if "VTECH_" not in name or len(uid) != 20 or not uid.isalnum() or not token:
            raise InvalidQr("version-1 record is not a VTech camera")
        cameras.append(Credentials(uid=uid, av_password=token, authkey="", name=name, plain=True))
    return cameras


def _v1(raw: bytes) -> Decoded:
    """`[0x01][len:1][AES-CBC]`; the plaintext is ASCII, four comma-separated fields per camera
    (idx, name, uid, token). The token is the AV password of a plain camera."""
    if len(raw) < 2:
        raise InvalidQr("version-1 QR too short")
    ct, _declared = body(raw, 2)
    errors = []
    for key, iv, label in key_candidates(QR_VERSION_V1):
        try:
            return Decoded(_v1_parse(decrypt(ct, key, iv)), [], label)
        except InvalidQr as err:
            errors.append(f"{label}: {err}")
    raise InvalidQr("version-1 QR, but no known key decodes it (" + "; ".join(errors) + ")")


def csv_records(raw: bytes) -> tuple[list[list[bytes]], str] | None:
    """A version 2-4 QR's records and the key that gave them, or None if no key does. Expected layout,
    never seen from a camera: `[ver][len:2 BE][AES-CBC]`, ASCII records separated by `|`, each five
    comma-separated fields (device name, uid, code, guid, mac)."""
    if len(raw) < 3:
        return None
    ct, declared = body(raw, 3)
    for key, iv, label in key_candidates(raw[0]):
        try:
            text = _trim(decrypt(ct, key, iv), declared).rstrip(b"\x00")
        except InvalidQr:
            return None
        if not text or not all(0x20 <= b <= 0x7E for b in text):
            continue
        records = [r.split(b",") for r in text.split(b"|")]
        if all(len(r) == 5 for r in records):
            return records, label
    return None


def decode(text: str) -> Decoded:
    """Every camera in the pairing-QR text that can be provisioned, and the ones that can't. Raises
    NoCredentials when none can, UntestedFormat for a version 2-4 QR, and InvalidQr otherwise."""
    raw = qr_bytes(text)
    if raw[0] == QR_VERSION:
        decoded = _v5(raw)
    elif raw[0] == QR_VERSION_V1:
        decoded = _v1(raw)
    elif raw[0] in QR_VERSIONS_UNTESTED:
        found = csv_records(raw)
        raise UntestedFormat(raw[0], found[1] if found else None, len(found[0]) if found else 0)
    else:
        raise InvalidQr(f"unexpected QR version byte {raw[:1].hex()} (expected 05 or 01)")
    if not decoded.cameras:
        missing = [s for s in decoded.skipped if s.reason == "no_credentials"]
        if missing:
            raise NoCredentials(missing, len(decoded.skipped))
        raise InvalidQr("the QR's camera records repeat a type, a layout this integration doesn't know")
    return decoded


def cameras(text: str) -> list[Credentials]:
    """Every camera in the pairing-QR text that can be provisioned, in QR order. Raises InvalidQr."""
    return decode(text).cameras


def provision(text: str, uid: str | None = None) -> Credentials:
    """The camera with `uid` from the pairing-QR text, or the first. Raises InvalidQr, and KeyError
    when no camera has `uid`."""
    found = cameras(text)
    if uid is None:
        return found[0]
    for c in found:
        if c.uid == uid:
            return c
    raise KeyError(uid)
