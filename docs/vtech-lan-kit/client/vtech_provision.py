#!/usr/bin/env python3
"""vtech_provision.py — offline credential provisioning for VTech baby monitors (RM5754HD tested).

Given the parent unit's **"Camera Pairing QR Code"** (the "Connect Mobile Phone"
code), this module recovers the LAN-direct credential set needed to connect
(`IOTC_Connect_ByUIDEx` + `avClientStartEx` for an enhanced camera, `IOTC_Connect_ByUID` +
`avClientStartEx` for a plain one) — **with no cloud login** — and it self-heals across
credential rotations (re-scan the QR).

The route (specified in `../docs/05-provisioning.md`):

    1. QR string --(base64)--> [ver=5][len:2 big-endian][AES-128-CBC ciphertext]
    2. plaintext = AES-128-CBC(key, iv).decrypt(ciphertext)   # NoPadding; key/iv per qr_key_candidates
    3. plaintext[:len] is a TLV: <camera-index:1> <type:1> <len:1> <value> ...
         type 2 = name   type 3 = UID   type 4 = AV password (plain camera)
         type 5 = AV password (enhanced camera)   type 7 = MAC   type 8 = model name
       Records are grouped by camera index; one QR can carry several cameras.
    4. enhanced camera: authKey = base62_8( HKDF-SHA256(salt=HKDF_MASTER_KEY, ikm=AV_password)[:8] each %62 )
       plain camera: no authKey (connect without one)
    => {uid, account="admin", av_password, authkey, plain}

A version-1 QR (`[0x01][len:1][AES-CBC]`, CSV `idx,name,uid,token` per camera) provisions a plain
camera: the token is its AV password and there is no authKey.

Versions 2-4 have never been seen from a camera. `--inspect` decodes them by their expected layout and lists
their cameras; `--untested` prints candidate credentials from one for testing, and nothing provisions from them.

The pairing-QR keys and HKDF_MASTER_KEY below are **app-wide static** — the same for every camera of
this family and non-rotating. The pairing-QR key is picked by (QR version, device type): version 3 has
its own key/IV; every other version uses one of two keys (device type VT or LF) under a shared IV, and
a standalone decoder just tries each (see qr_key_candidates). Only the per-camera **UID** and
**AV password** come from the QR; the UID is stable and the AV password rotates (on a
Wi-Fi change or an "update security key" re-pair). Because the authKey is a
deterministic HKDF of the AV password, re-scanning the QR recovers a working set
after any rotation.

Pure-Python crypto (hmac/hashlib) for HKDF; AES-128-CBC via `cryptography` or
`pycryptodome` if present, else a tiny built-in AES-CBC fallback (no third-party dep
required). Reading a QR out of a photo needs `pyzbar` or `opencv-python`; decoding a
QR you have already read as text does not.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass

# --- app-wide static provisioning constants (see ../docs/05-provisioning.md) -----------
# The same for every camera of this family, and not rotating. They are embedded here
# so a user supplies only their own pairing QR.
#
# The pairing-QR AES key is chosen by (QR version, device type). Every version except 3
# uses one of two keys under a shared IV, picked by device type (VT or LF); version 3 uses
# its own key and IV. A decoder that does not
# know the device type tries each applicable key (see qr_key_candidates).
QR_AES_KEY_VT   = bytes.fromhex("853bc0248503eea465877351f3ae6fe1")  # pairing-QR key, VT device type
QR_AES_KEY_LF   = bytes.fromhex("7a3bc0248503eea465877351f3ae6fe1")  # pairing-QR key, LF device type
QR_AES_IV       = bytes.fromhex("384ce8a20d21a518997189cf62413a0f")  # shared IV for VT and LF
QR_V3_KEY       = bytes.fromhex("71659aeadad337b71d41be70a26e7cfc")  # pairing-QR key, version 3
QR_V3_IV        = bytes.fromhex("a09880f6746773359d878f358d88172c")  # pairing-QR IV, version 3
QR_AES_KEY      = QR_AES_KEY_VT                                       # back-compat alias (VT key)
HKDF_MASTER_KEY = bytes.fromhex("45c9d8785a856d4ee1247d91e094175c")  # authKey HKDF salt
SOFTAP_KEY_A    = bytes.fromhex("0901ff5366843a621790bcbbccae2cf0")  # SoftAP PSK AES-128 key A
SOFTAP_KEY_B    = bytes.fromhex("1951ad96dc527a88982feab008335586")  # SoftAP PSK AES-128 key B

# Factory defaults, app-wide and non-rotating. These are low-entropy public defaults a
# fresh/factory-reset camera uses until it is provisioned (not per-camera secrets): the
# AV password of an unprovisioned camera, and the SSID/PSK the camera reverts its SoftAP
# to. Kept here so 07-wifi-pairing.md can name them without printing the values.
FACTORY_AV_PASSWORD = "26801544"    # AV password of a fresh / factory-reset camera
SOFTAP_DEFAULT_SSID = "VTECH"       # built-in SoftAP SSID (the revert-to-SoftAP pair)
SOFTAP_DEFAULT_PSK  = "12345Qwert"  # built-in SoftAP PSK (the revert-to-SoftAP pair)

AV_ACCOUNT = "admin"  # constant AV-channel account for the RM series
_BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

# TLV field types seen in the pairing QR.
TLV_NAME, TLV_UID, TLV_AVPWD_PLAIN, TLV_AVPWD, TLV_MAC, TLV_MODEL = 2, 3, 4, 5, 7, 8


# --- AES-128-CBC (prefer a real lib; fall back to a minimal pure-Python impl) ----------
def _aes_cbc_decrypt(key: bytes, iv: bytes, ct: bytes) -> bytes:
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        return Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor().update(ct)
    except Exception:
        pass
    try:
        from Crypto.Cipher import AES
        return AES.new(key, AES.MODE_CBC, iv).decrypt(ct)
    except Exception:
        pass
    return _AES(key).cbc_decrypt(iv, ct)


class _AES:
    """Minimal AES-128 (decrypt) + CBC, dependency-free fallback."""
    _SB = None
    _ISB = None
    _RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)

    def __init__(self, key: bytes):
        if _AES._SB is None:
            _AES._build_tables()
        assert len(key) == 16
        self.rk = self._expand(key)

    @classmethod
    def _build_tables(cls):
        p = q = 1
        sbox = [0] * 256
        while True:
            p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
            q ^= q << 1; q ^= q << 2; q ^= q << 4; q &= 0xFF
            if q & 0x80:
                q ^= 0x09
            x = q ^ ((q << 1) | (q >> 7)) ^ ((q << 2) | (q >> 6)) \
                  ^ ((q << 3) | (q >> 5)) ^ ((q << 4) | (q >> 4)) ^ 0x63
            sbox[p] = x & 0xFF
            if p == 1:
                break
        sbox[0] = 0x63
        inv = [0] * 256
        for i, v in enumerate(sbox):
            inv[v] = i
        cls._SB, cls._ISB = sbox, inv

    def _expand(self, key):
        w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
        for i in range(4, 44):
            t = list(w[i - 1])
            if i % 4 == 0:
                t = t[1:] + t[:1]
                t = [self._SB[b] for b in t]
                t[0] ^= self._RCON[i // 4 - 1]
            w.append([a ^ b for a, b in zip(w[i - 4], t)])
        return w

    @staticmethod
    def _xtime(a):
        return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else (a << 1)

    def _mul(self, a, b):
        r = 0
        for _ in range(8):
            if b & 1:
                r ^= a
            b >>= 1
            a = self._xtime(a)
        return r

    def _dec_block(self, blk):
        s = [[blk[r + 4 * c] for c in range(4)] for r in range(4)]

        def addrk(rnd):
            for c in range(4):
                for r in range(4):
                    s[r][c] ^= self.rk[rnd * 4 + c][r]

        addrk(10)
        for rnd in range(9, 0, -1):
            for r in range(1, 4):  # inv shiftrows (rotate right by row index)
                s[r] = s[r][-r:] + s[r][:-r]
            for r in range(4):
                for c in range(4):
                    s[r][c] = self._ISB[s[r][c]]
            addrk(rnd)
            for c in range(4):  # inv mixcolumns
                a = [s[r][c] for r in range(4)]
                s[0][c] = self._mul(a[0], 14) ^ self._mul(a[1], 11) ^ self._mul(a[2], 13) ^ self._mul(a[3], 9)
                s[1][c] = self._mul(a[0], 9) ^ self._mul(a[1], 14) ^ self._mul(a[2], 11) ^ self._mul(a[3], 13)
                s[2][c] = self._mul(a[0], 13) ^ self._mul(a[1], 9) ^ self._mul(a[2], 14) ^ self._mul(a[3], 11)
                s[3][c] = self._mul(a[0], 11) ^ self._mul(a[1], 13) ^ self._mul(a[2], 9) ^ self._mul(a[3], 14)
        for r in range(1, 4):  # inv shiftrows for final round
            s[r] = s[r][-r:] + s[r][:-r]
        for r in range(4):
            for c in range(4):
                s[r][c] = self._ISB[s[r][c]]
        addrk(0)
        return bytes(s[r][c] for c in range(4) for r in range(4))

    def cbc_decrypt(self, iv, ct):
        out = bytearray()
        prev = iv
        for i in range(0, len(ct), 16):
            blk = ct[i:i + 16]
            dec = self._dec_block(blk)
            out += bytes(a ^ b for a, b in zip(dec, prev))
            prev = blk
        return bytes(out)


# --- HKDF-SHA256 + base62 (the authKey derivation) -------------------------------------
def hkdf_sha256(salt: bytes, ikm: bytes, info: bytes = b"", length: int = 16) -> bytes:
    """RFC-5869 HKDF-SHA256 (Extract then Expand)."""
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    okm, t, ctr = b"", b"", 0
    while len(okm) < length:
        ctr += 1
        t = hmac.new(prk, t + info + bytes([ctr]), hashlib.sha256).digest()
        okm += t
    return okm[:length]


def derive_authkey(av_password: str, master_key: bytes = HKDF_MASTER_KEY) -> str:
    """authKey = base62_8( HKDF-SHA256(salt=master_key, ikm=av_password)[:8] each %62 )."""
    okm = hkdf_sha256(master_key, av_password.encode())
    return "".join(_BASE62[b % 62] for b in okm[:8])


# --- SoftAP PSK derivation (first-time Wi-Fi pairing, see ../docs/07-wifi-pairing.md) ----
def _aes_ecb_encrypt_block(key: bytes, block: bytes) -> bytes:
    """AES-128 ECB of a single 16-byte block. Tries the same libs as the QR path."""
    if len(key) != 16:
        raise ValueError(f"key must be 16 bytes (got {len(key)})")
    if len(block) != 16:
        raise ValueError(f"block must be 16 bytes (got {len(block)})")
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        pass
    else:
        return Cipher(algorithms.AES(key), modes.ECB()).encryptor().update(block)
    try:
        from Crypto.Cipher import AES
    except ImportError:
        pass
    else:
        return AES.new(key, AES.MODE_ECB).encrypt(block)
    raise RuntimeError(
        "derive_softap_psk needs an AES encrypt primitive: install 'cryptography' "
        "or 'pycryptodome'. (The QR-decrypt path has a tiny built-in decrypt-only "
        "fallback, but SoftAP needs AES encrypt.)"
    )


def derive_softap_psk(bssid: str,
                      key_a: bytes = SOFTAP_KEY_A,
                      key_b: bytes = SOFTAP_KEY_B) -> str:
    """Derive the camera's SoftAP WPA2-PSK from its BSSID.

    `bssid` is the 17-character colon-separated form a scanner reports (e.g.
    "02:11:22:33:AB:12"); it is normalised to upper-case before derivation, since the
    camera derives the PSK over the upper-case hex string and a lower-case input would
    give a different PSK. The derivation is deterministic:

        B      = bssid.encode() + b"\\x00"          # 18 bytes
        C0     = AES-ECB(KEY_A, B[0:16])
        tail   = bytes([B[16]^C0[0], B[17]^C0[1]]) + C0[2:16]
        C1     = AES-ECB(KEY_A, tail)
        FINAL  = AES-ECB(KEY_B, C0 XOR C1)
        PSK    = "".join("%x" % b for b in FINAL[0:8])        # NOT %02x

    The PSK is 8..16 hex characters long (bytes below 16 contribute 1 char, not 2).
    See ../docs/07-wifi-pairing.md for the kit-doc specification.
    """
    if len(bssid) != 17 or any(bssid[i] != ":" for i in (2, 5, 8, 11, 14)):
        raise ValueError(f"bssid must be 17 chars, colon-separated (got {bssid!r})")
    bssid = bssid.upper()
    b = bssid.encode("ascii") + b"\x00"
    c0 = _aes_ecb_encrypt_block(key_a, b[0:16])
    tail = bytes([b[16] ^ c0[0], b[17] ^ c0[1]]) + c0[2:16]
    c1 = _aes_ecb_encrypt_block(key_a, tail)
    final = _aes_ecb_encrypt_block(key_b, bytes(x ^ y for x, y in zip(c0, c1)))
    return "".join("%x" % byte for byte in final[0:8])


# --- pairing-QR decode -----------------------------------------------------------------
def qr_key_candidates(version: int) -> list[tuple[bytes, bytes, str]]:
    """The (key, IV, label) pairs to try for a pairing QR of the given version.

    The device type (VT or LF) that selects between the two non-v3 keys is
    not encoded in the QR, so a standalone decoder tries both.
    """
    if version == 3:
        return [(QR_V3_KEY, QR_V3_IV, "v3")]
    return [(QR_AES_KEY_VT, QR_AES_IV, "VT"), (QR_AES_KEY_LF, QR_AES_IV, "LF")]


def _decode_v5_cameras(pt: bytes) -> list[dict]:
    """Walk a decrypted v5 TLV plaintext into camera records (see decode_pairing_qr_all)."""
    groups: dict[int, dict[int, bytes]] = {}
    i = 0
    while i + 3 <= len(pt):
        idx, t, ln = pt[i], pt[i + 1], pt[i + 2]
        if i + 3 + ln > len(pt):
            break
        if t != 0:  # type 0 records are padding
            groups.setdefault(idx, {})[t] = pt[i + 3:i + 3 + ln]
        i += 3 + ln
    cameras = []
    for idx, fields in groups.items():
        if TLV_UID not in fields:
            continue
        plain = TLV_AVPWD_PLAIN in fields and TLV_AVPWD not in fields   # both: enhanced
        pwd = fields.get(TLV_AVPWD_PLAIN if plain else TLV_AVPWD)
        if not pwd:
            continue
        mac = fields.get(TLV_MAC, b"")
        cameras.append({
            "index": idx,
            "uid": fields[TLV_UID].decode("latin1"),
            "av_password": pwd.decode("latin1"),
            "plain": plain,
            "name": fields.get(TLV_NAME, b"").decode("latin1"),
            "mac": ":".join(f"{b:02x}" for b in mac) if mac else "",
            "fields": fields,
        })
    if not cameras:
        raise ValueError(f"QR decode produced no usable camera (indexes={sorted(groups)})")
    return cameras


def decode_pairing_qr_all(qr: str,
                          key: bytes | None = None,
                          iv: bytes | None = None) -> list[dict]:
    """Decode a version-5 'Camera Pairing QR Code' string into one record per camera.

    Returns [{index, uid, av_password, plain, name, mac, fields:{type:bytes}}], in QR order.
    `plain` is True when the password is under TLV type 4 (plain camera, no authKey) and False
    for type 5 (enhanced camera). Type 8 is the model name, not a credential. Cameras missing a UID or a
    password are skipped. `qr` is the raw text the QR encodes (whitespace tolerated).

    With no explicit key/IV, each applicable key is tried (see qr_key_candidates) and the first
    that yields a usable camera wins; pass key and iv to force one.
    """
    raw = base64.b64decode("".join(qr.split()) + "===")
    if not raw or raw[0] != 5:
        raise ValueError(f"unexpected QR version byte {raw[:1]!r} (expected 0x05)")
    if len(raw) < 3:
        raise ValueError("QR too short for the version-5 header")
    plain_len = int.from_bytes(raw[1:3], "big")
    ct = raw[3:]
    if len(ct) % 16:
        raise ValueError(f"ciphertext not block-aligned ({len(ct)} bytes)")
    candidates = [(key, iv, "given")] if key is not None else qr_key_candidates(5)
    errors = []
    for k, v, label in candidates:
        try:
            return _decode_v5_cameras(_aes_cbc_decrypt(k, v, ct)[:plain_len])
        except ValueError as err:
            errors.append(f"{label}: {err}")
    raise ValueError("no key decoded this version-5 QR (" + "; ".join(errors) + ")")


def decode_pairing_qr(qr: str,
                      key: bytes | None = None,
                      iv: bytes | None = None) -> dict:
    """Decode a version-5 pairing QR and return its first camera (see decode_pairing_qr_all)."""
    return decode_pairing_qr_all(qr, key, iv)[0]


def _parse_v1_records(pt: bytes) -> list[dict]:
    parts = pt.rstrip(b"\x00").decode("latin1").split(",")
    if not parts or len(parts) % 4:
        raise ValueError(f"v1 payload is not a whole number of 4-field records ({len(parts)} fields)")
    return [{"idx": parts[i], "name": parts[i + 1], "uid": parts[i + 2], "token": parts[i + 3]}
            for i in range(0, len(parts), 4)]


def decode_v1_qr(qr: str, key: bytes | None = None, iv: bytes | None = None) -> list[dict]:
    """Decode a version-1 pairing QR into its per-camera records.

    A v1 QR is `[0x01][plaintext_len:1][AES-128-CBC ciphertext]` under the same key family as the
    v5 QR (VT/LF selection; see qr_key_candidates). The plaintext is ASCII, comma-separated, four
    fields per camera, one or more cameras per code:  idx,name,uid,token[,idx,name,uid,token ...].

    The 8-character `token` is the AV password of a plain-mode camera. Whether a version-1 camera
    can instead be in enhanced mode is unconfirmed. Match cameras by `uid`, not `idx`.
    With no explicit key/IV, each applicable key is tried. Returns [{idx, name, uid, token}].
    """
    raw = base64.b64decode("".join(qr.split()) + "===")
    if not raw or raw[0] != 1:
        raise ValueError(f"not a version-1 QR (version byte {raw[:1]!r})")
    if len(raw) < 2:
        raise ValueError("QR too short for the version-1 header")
    ct = raw[2:]
    if len(ct) % 16:
        raise ValueError(f"ciphertext not block-aligned ({len(ct)} bytes)")
    candidates = [(key, iv, "given")] if key is not None else qr_key_candidates(1)
    errors = []
    for k, v, label in candidates:
        try:
            return _parse_v1_records(_aes_cbc_decrypt(k, v, ct)[:raw[1]])
        except (ValueError, UnicodeDecodeError) as err:
            errors.append(f"{label}: {err}")
    raise ValueError("no key decoded this version-1 QR (" + "; ".join(errors) + ")")


# The QR report: the QR described by shape only (version byte, lengths, record types, character
# classes, masked fields), never a value from it. A masked field keeps its layout and punctuation
# with each letter as A or a and each digit as 9, so `VTECH_5754_ab12` reads `AAAAA_9999_aa99`.
# It prints the same lines as the integration's compatibility report, plus a `key:` line.
def _chars(value: bytes) -> str:
    """The character class of a field: alnum, ascii (printable, with symbols), or binary."""
    if value and all(48 <= b <= 57 or 65 <= b <= 90 or 97 <= b <= 122 for b in value):
        return "alnum"
    if all(0x20 <= b <= 0x7E for b in value):
        return "ascii"
    return "binary"


def _field(value: bytes) -> str:
    return f"{len(value)} {_chars(value)}"


def _mask(value: bytes) -> str:
    """The field's shape: upper-case letters as A, lower-case as a, digits as 9, other printable
    characters kept; a field with any non-printable byte as its length only."""
    if not all(0x20 <= b <= 0x7E for b in value):
        return f"<{len(value)} bytes binary>"
    return "".join("A" if 65 <= b <= 90 else "a" if 97 <= b <= 122 else "9" if 48 <= b <= 57 else chr(b)
                   for b in value)


def _text_kind(text: str) -> str:
    """What a text that isn't base64 most likely is."""
    t = text.strip()
    low = t.lower()
    if low.startswith("wifi:"):
        return "a Wi-Fi QR (WIFI:...)"
    if low.startswith(("http://", "https://")):
        return "a URL"
    if t.startswith(("{", "[")):
        return "JSON"
    return "text"


def _dec(ct: bytes, key: bytes, iv: bytes) -> bytes | None:
    """The plaintext, or None if the ciphertext isn't whole blocks."""
    return _aes_cbc_decrypt(key, iv, ct) if ct and len(ct) % 16 == 0 else None


def _trim(pt: bytes, declared: int) -> bytes:
    """The plaintext cut to its declared length, when that fits."""
    return pt[:declared] if 0 < declared <= len(pt) else pt


def _walk_tlv(pt: bytes) -> tuple[list[tuple[int, int, bytes]], bool]:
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


def _group_tlv(records: list[tuple[int, int, bytes]]) -> list[tuple[int, dict[int, bytes], set[int]]]:
    """Records grouped by camera index, in QR order: (index, {type: value}, types seen more than once)."""
    groups: dict[int, tuple[dict[int, bytes], set[int]]] = {}
    for idx, typ, value in records:
        fields, repeated = groups.setdefault(idx, ({}, set()))
        if typ in fields:
            repeated.add(typ)
        fields[typ] = value
    return [(idx, f, r) for idx, (f, r) in groups.items()]


def _has_credentials(records: list[tuple[int, int, bytes]]) -> bool:
    return any(f.get(TLV_UID) and (f.get(TLV_AVPWD_PLAIN) or f.get(TLV_AVPWD))
               for _idx, f, _rep in _group_tlv(records))


def _v5_records(raw: bytes) -> tuple[list[tuple[int, int, bytes]], bool, str] | None:
    """A version-5 QR's TLV records, whether they walked cleanly, and the key that gave them; None if no key
    gives records that carry credentials or walk cleanly. A key whose records carry credentials wins over one
    whose records only walk cleanly; on a tie, the first key."""
    if len(raw) < 3:
        return None
    ct, declared = raw[3:], int.from_bytes(raw[1:3], "big")
    best = None
    for key, iv, label in qr_key_candidates(5):
        pt = _dec(ct, key, iv)
        if pt is None:
            return None
        records, clean = _walk_tlv(_trim(pt, declared))
        score = (_has_credentials(records), clean)
        if records and any(score) and (best is None or score > best[0]):
            best = (score, records, clean, label)
    return (best[1], best[2], best[3]) if best else None


def _csv_records(raw: bytes) -> tuple[list[list[bytes]], str] | None:
    """A version 2-4 QR's records and the key that gave them, or None if no key does. Expected layout,
    never seen from a camera: `[ver][len:2 BE][AES-CBC]`, ASCII records separated by `|`, each five
    comma-separated fields (device name, uid, code, guid, mac). See ../docs/05-provisioning.md."""
    if len(raw) < 3:
        return None
    ct, declared = raw[3:], int.from_bytes(raw[1:3], "big")
    for key, iv, label in qr_key_candidates(raw[0]):
        pt = _dec(ct, key, iv)
        if pt is None:
            return None
        text = _trim(pt, declared).rstrip(b"\x00")
        if not text or not all(0x20 <= b <= 0x7E for b in text):
            continue
        records = [r.split(b",") for r in text.split(b"|")]
        if all(len(r) == 5 for r in records):
            return records, label
    return None


def _shape(pt: bytes) -> str:
    """How a decrypted plaintext looks."""
    text = pt.rstrip(b"\x00")
    records, clean = _walk_tlv(pt)
    if records and clean:
        return "TLV records"
    if text and all(0x20 <= b <= 0x7E for b in text):
        return f"ASCII, {text.count(b',') + 1} comma-separated fields" if b"," in text else "ASCII"
    return "binary (not TLV or ASCII: a different key, or not this envelope)"


def _header_lines(declared: int, ct: bytes) -> list[str]:
    lines = [f"header: length field {declared}; ciphertext {len(ct)} bytes; "
             f"block aligned {'yes' if len(ct) % 16 == 0 else 'no'}"]
    if len(ct) < declared:
        lines.append("note: ciphertext shorter than the length field: the text looks cut short")
    return lines


def _v5_lines(raw: bytes) -> list[str]:
    if len(raw) < 3:
        return ["header: too short for a version-5 header (3 bytes)"]
    ct, declared = raw[3:], int.from_bytes(raw[1:3], "big")
    lines = _header_lines(declared, ct)
    found = _v5_records(raw)
    if found is None:
        pt = _dec(ct, QR_AES_KEY_VT, QR_AES_IV)
        if pt is not None:
            lines.append("key: none of VT, LF gives TLV records")
            lines.append(f"plaintext (VT key): {_shape(pt)}")
        return lines
    records, clean, key = found
    lines.append(f"key: {key}")
    lines.append("plaintext: TLV records" if clean else
                 "plaintext: TLV records, then bytes that aren't (a record that doesn't fit, or padding that isn't zero)")
    groups = _group_tlv(records)
    lines.append(f"cameras in QR: {len(groups)}")
    known = {TLV_NAME, TLV_UID, TLV_AVPWD_PLAIN, TLV_AVPWD, TLV_MAC, TLV_MODEL}
    for n, (idx, f, repeated) in enumerate(groups, 1):
        types = " ".join(f"{t}:{len(v)}" for t, v in sorted(f.items()))
        lines.append(f"camera {n}: index {idx}; types (type:length) {types}")
        parts = [f"uid {_field(f[TLV_UID])}" if TLV_UID in f else "uid missing"]
        if TLV_AVPWD_PLAIN in f and TLV_AVPWD in f:
            parts.append("password: both type 4 (plain) and type 5 (enhanced); enhanced used")
        elif TLV_AVPWD in f:
            parts.append(f"password type 5 (enhanced) {_field(f[TLV_AVPWD])}")
        elif TLV_AVPWD_PLAIN in f:
            parts.append(f"password type 4 (plain) {_field(f[TLV_AVPWD_PLAIN])}")
        else:
            parts.append("password missing")
        if TLV_NAME in f:
            parts.append(f"name has VTECH_ {'yes' if b'VTECH_' in f[TLV_NAME] else 'no'}")
        if TLV_MODEL in f:
            parts.append(f"model (type 8) {_field(f[TLV_MODEL])}")
        if repeated:
            parts.append(f"repeats types {' '.join(str(t) for t in sorted(repeated))}")
        unknown = sorted(set(f) - known)
        if unknown:
            parts.append(f"unknown types {' '.join(str(t) for t in unknown)}")
        lines.append(f"camera {n}: " + "; ".join(parts))
        lines.append(f"camera {n}: masked " + " ".join(f"{t}={_mask(v)}" for t, v in sorted(f.items())))
    return lines


def _v1_lines(raw: bytes) -> list[str]:
    if len(raw) < 2:
        return ["header: too short for a version-1 header (2 bytes)"]
    ct, declared = raw[2:], raw[1]
    lines = _header_lines(declared, ct)
    pt, key = None, None
    for k, iv, label in qr_key_candidates(1):
        p = _dec(ct, k, iv)
        if p is not None and (text := p.rstrip(b"\x00")) and all(0x20 <= b <= 0x7E for b in text):
            pt, key = p, label
            break
    if pt is None:
        pt = _dec(ct, QR_AES_KEY_VT, QR_AES_IV)
        if pt is not None:
            lines.append("key: none of VT, LF gives ASCII")
            lines.append(f"plaintext (VT key): {_shape(pt)}")
        return lines
    lines.append(f"key: {key}")
    lines.append(f"plaintext: {_shape(pt)}")
    text = pt.rstrip(b"\x00")
    parts = text.split(b",")
    lines.append(f"masked: {_mask(text)}")
    lines.append(f"fields: {len(parts)} ({'a multiple of 4' if len(parts) % 4 == 0 else 'not a multiple of 4'})")
    for n, i in enumerate(range(0, len(parts) - len(parts) % 4, 4), 1):
        idx, name, uid, token = parts[i:i + 4]
        lines.append(f"camera {n}: idx {_field(idx)}; name has VTECH_ {'yes' if b'VTECH_' in name else 'no'}; "
                     f"uid {_field(uid)}; token {_field(token)}")
    return lines


def _csv_lines(raw: bytes) -> list[str]:
    """A version 2-4 QR: comma-separated records, by their expected layout (never seen from a camera)."""
    if len(raw) < 3:
        return ["header: too short for a 3-byte header"]
    ct, declared = raw[3:], int.from_bytes(raw[1:3], "big")
    lines = _header_lines(declared, ct)
    found = _csv_records(raw)
    if found is None:
        labels = ", ".join(label for _k, _iv, label in qr_key_candidates(raw[0]))
        lines.append(f"key: none of {labels} gives records of 5 comma-separated fields")
        k, iv, _label = qr_key_candidates(raw[0])[0]
        pt = _dec(ct, k, iv)
        if pt is not None:
            lines.append(f"plaintext (first key): {_shape(pt)}")
        return lines
    records, key = found
    lines.append(f"key: {key}")
    lines.append(f"records: {len(records)}, 5 fields each")
    for n, fields in enumerate(records, 1):
        lines.append(f"record {n}: " + "; ".join(_field(f) for f in fields))
        lines.append(f"record {n}: masked " + ",".join(_mask(f) for f in fields))
    return lines


def _unknown_lines(raw: bytes) -> list[str]:
    """An unknown version byte: try the known envelope with each header size and each key."""
    lines = []
    keys = qr_key_candidates(0) + qr_key_candidates(3)
    for header in (1, 2, 3):
        ct = raw[header:]
        if not ct or len(ct) % 16:
            lines.append(f"try header {header} bytes: ciphertext {len(ct)} bytes, not block aligned")
            continue
        for k, iv, label in keys:
            pt = _dec(ct, k, iv)
            if pt is None:
                continue
            records, clean = _walk_tlv(pt)
            text = pt.rstrip(b"\x00")
            if records and clean:
                values: dict[int, list[str]] = {}
                for idx, typ, value in records:
                    values.setdefault(idx, []).append(f"{typ}={_mask(value)}")
                lines.append(f"try header {header} bytes, key {label}: records (camera index: type=masked) "
                             + "; ".join(f"{idx}: " + " ".join(v) for idx, v in values.items()))
            elif text and all(0x20 <= b <= 0x7E for b in text):
                lines.append(f"try header {header} bytes, key {label}: masked {_mask(text)}")
        if not any(line.startswith(f"try header {header} bytes, key") for line in lines):
            lines.append(f"try header {header} bytes: no key gives TLV or ASCII")
    return lines


def qr_report_lines(text: str) -> list[str]:
    """The QR described by shape only, safe to paste into an issue. Never raises."""
    compact = "".join(text.split())
    lines = [f"input: {len(text)} characters ({len(compact)} without whitespace)"]
    if not compact:
        return lines + ["input: empty"]
    if not all(c.isalnum() and c.isascii() or c in "+/=" for c in compact):
        return lines + [f"base64: no; the text looks like {_text_kind(text)}"]
    try:
        raw = base64.b64decode(compact + "===")
    except ValueError:
        return lines + ["base64: no (does not decode)"]
    lines.append(f"base64: yes; {len(raw)} bytes")
    if not raw:
        return lines
    try:
        if raw[0] == 5:
            return lines + ["version: 0x05 (known: TLV records)"] + _v5_lines(raw)
        if raw[0] == 1:
            return lines + ["version: 0x01 (known: comma-separated)"] + _v1_lines(raw)
        if raw[0] in (2, 3, 4):
            return (lines + [f"version: 0x{raw[0]:02x} (expected comma-separated records; never seen from a camera)"]
                    + _csv_lines(raw))
        return lines + [f"version: 0x{raw[0]:02x} (unknown)"] + _unknown_lines(raw)
    except Exception as err:                         # the report must never fail
        return lines + [f"report: crashed ({type(err).__name__})"]


# --- QR format inspection ----------------------------------------------------------------------------
# inspect_qr() classifies any pairing QR by its version byte, so a user can see whether their model can
# be provisioned from the QR, and adds the QR report for anything it can't decode.
# See ../docs/05-provisioning.md, "Other QR formats".
def _v5_verdict(raw: bytes) -> tuple[str, str]:
    """Why a version-5 QR gave no usable camera: (verdict, detail)."""
    found = _v5_records(raw)
    if found:
        records, _clean, label = found
        return ("v5-no-credentials",
                f"decrypts with the {label} key and lists {len(_group_tlv(records))} camera(s), but none has both "
                "a UID and an AV password, so the credentials are not in this QR")
    return "v5-malformed", "version-5 header, but no known key decrypts the body to TLV records"


def inspect_qr(qr: str) -> dict:
    """Classify a pairing-QR string without assuming the documented v5 format.

    Returns {version, provisionable, verdict, detail, cameras:[{uid,name,mode}], report:[lines]}.
    `version` is the leading byte (or None if the text is not base64); `provisionable` is whether the
    full credential set can be derived from this QR offline; `report` is qr_report_lines().
    """
    report = qr_report_lines(qr)
    try:
        raw = base64.b64decode("".join(qr.split()) + "===")
    except (ValueError, TypeError) as err:  # binascii.Error is a ValueError
        return {"version": None, "provisionable": False, "verdict": "not-base64",
                "detail": f"the text is not valid base64: {err}", "cameras": [], "report": report}
    if not raw:
        return {"version": None, "provisionable": False, "verdict": "empty",
                "detail": "the text decoded to no bytes", "cameras": [], "report": report}
    ver = raw[0]
    if ver == 5:
        try:
            cams = decode_pairing_qr_all(qr)
        except ValueError:
            verdict, detail = _v5_verdict(raw)
            return {"version": 5, "provisionable": False, "verdict": verdict, "detail": detail,
                    "cameras": [], "report": report}
        return {"version": 5, "provisionable": True, "verdict": "v5-ok",
                "detail": "documented format: the QR carries each camera's UID and AV password, so "
                          "the full credential set can be provisioned offline from it. A camera "
                          "with a type-4 password is plain (no authKey); type 5 is enhanced.",
                "cameras": [{"uid": c["uid"], "name": c["name"],
                             "mode": "plain" if c["plain"] else "enhanced"} for c in cams],
                "report": report}
    if ver == 1:
        try:
            cams = decode_v1_qr(qr)
        except ValueError as err:
            return {"version": 1, "provisionable": False, "verdict": "v1-malformed",
                    "detail": f"version-1 header, but the body did not decode: {err}", "cameras": [],
                    "report": report}
        return {"version": 1, "provisionable": True, "verdict": "v1-plain",
                "detail": "this format carries each camera's UID and an 8-character token, the AV "
                          "password of a plain-mode camera. Provision it with no authKey. Whether a "
                          "version-1 camera can be in enhanced mode is unconfirmed.",
                "cameras": [{"uid": c["uid"], "name": c["name"], "mode": "plain"} for c in cams],
                "report": report}
    if ver in (2, 3, 4):
        try:
            info = decode_untested_qr(qr)
        except ValueError:
            return {"version": ver, "provisionable": False, "verdict": f"v{ver}-malformed",
                    "detail": f"a version-{ver} QR is a format we know of but have never seen from a camera, "
                              "and no known key decrypts this one to the expected records",
                    "cameras": [], "report": report}
        mode = "enhanced" if ver == 3 else "plain"
        usable = [r for r in info["records"] if _looks_like_uid(r["uid"]) and r["code"]]
        return {"version": ver, "provisionable": False, "untested": bool(usable), "verdict": f"v{ver}-untested",
                "detail": f"a version-{ver} QR: it decrypts with the {info['key']} key into "
                          f"{len(info['records'])} record(s) of the expected five fields (device name, UID, "
                          f"credential, device identifier, MAC), {len(usable)} with a UID-shaped field. This "
                          "format has never been seen from a camera, so what the credential field holds is "
                          f"unconfirmed. It is expected to be the camera's AV password, of "
                          f"{'an enhanced' if ver == 3 else 'a plain'}-mode camera.",
                "cameras": [{"uid": r["uid"], "name": r["name"], "mode": f"{mode} (expected)"} for r in usable],
                "report": report}
    return {"version": ver, "provisionable": False, "verdict": "unknown-version",
            "detail": f"version byte 0x{ver:02x} is not a pairing-QR format this tool knows",
            "cameras": [], "report": report}


def format_inspection(info: dict) -> str:
    """One-screen summary of inspect_qr()'s result. A QR that can't be provisioned gets its report,
    which holds no values; a provisionable one lists its cameras' UIDs."""
    head = (f"QR format: version {info['version']}" if info["version"] is not None
            else "QR format: unrecognised")
    lines = [f"{head}  ({info['verdict']})", info["detail"]]
    for c in info["cameras"]:
        mode = f"  mode={c['mode']}" if c.get("mode") else ""
        lines.append(f"  camera: UID={c['uid']}  name={c['name']}{mode}")
    lines.append("provisionable offline from this QR: " + ("yes" if info["provisionable"] else "no"))
    if info.get("untested"):
        lines += ["", "To test a camera listed above on your own camera (this logs in only and changes nothing):",
                  "  1. Print its candidate credentials (they are secret: don't paste them anywhere):",
                  "       python3 vtech_provision.py --qr '<the QR text>' --untested --uid <UID> --env",
                  "  2. Log in with them, from a computer on the camera's network:",
                  "       VTECH_PWD=<the VTECH_PWD value> vtech-link probe <UID>",
                  "     (`pip install vtech-link`; or vtech_probe.py, which needs the vendor's SDK.)",
                  "  3. Please report what probe says, with the QR report below (COMPATIBILITY.md, Step 4)."]
    if not info["provisionable"]:
        lines += ["", "QR report (values masked: letters as A/a, digits as 9, binary as its length; "
                      "safe to paste into an issue):"] + [f"  {line}" for line in info["report"]]
    return "\n".join(lines)


def read_qr_image(path: str) -> str:
    """Read the base64 pairing-QR payload from an image file (a photo of the parent unit).

    Tries pyzbar, then OpenCV's QRCodeDetector (with a few preprocessing fallbacks for
    glare/perspective). Needs one of those libs installed; the crypto path above does not.
    """
    try:
        from pyzbar.pyzbar import decode as _zbar
        from PIL import Image
        res = _zbar(Image.open(path))
        if res:
            return res[0].data.decode("latin1")
    except Exception:
        pass
    try:
        import cv2
        im = cv2.imread(path)
        if im is None:
            raise ValueError(f"cannot read image: {path}")
        det = cv2.QRCodeDetector()
        data, _, _ = det.detectAndDecode(im)
        if data:
            return data
        gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        for scale in (1, 2, 3):
            g = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            for prep in ("raw", "otsu", "adaptive"):
                if prep == "raw":
                    t = g
                elif prep == "otsu":
                    _, t = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
                else:
                    t = cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                              cv2.THRESH_BINARY, 31, 5)
                data, _, _ = det.detectAndDecode(t)
                if data:
                    return data
        raise ValueError("no QR code decoded from image (try a sharper, flatter photo)")
    except ImportError:
        raise RuntimeError("reading a QR image needs 'pyzbar' or 'opencv-python' installed; "
                           "or decode the QR yourself and pass the text via --qr")


@dataclass
class Credentials:
    uid: str
    account: str
    av_password: str
    authkey: str       # "" for a plain camera
    plain: bool = False
    name: str = ""

    def as_env(self) -> str:
        out = (f"export VTECH_UID={self.uid}\n"
               f"export VTECH_ACCOUNT={self.account}\n"
               f"export VTECH_PWD={self.av_password}\n")
        if self.plain:
            out += "export VTECH_PLAIN=1\n"
        else:
            out += f"export VTECH_AUTHKEY={self.authkey}\n"
        return out


def _creds(uid: str, pwd: str, plain: bool, name: str) -> Credentials:
    return Credentials(uid=uid, account=AV_ACCOUNT, av_password=pwd,
                       authkey="" if plain else derive_authkey(pwd), plain=plain, name=name)


def decode_untested_qr(qr: str) -> dict:
    """Decode a version 2-4 pairing QR by its expected layout (never seen from a camera; see
    ../docs/05-provisioning.md, "Other QR formats"). Returns {version, key, records:[{name, uid, code, guid,
    mac}]}, the fields as text. Raises ValueError if it isn't one, or no known key gives that layout."""
    raw = base64.b64decode("".join(qr.split()) + "===")
    if not raw or raw[0] not in (2, 3, 4):
        raise ValueError(f"unexpected QR version byte {raw[:1]!r} (expected 0x02, 0x03 or 0x04)")
    found = _csv_records(raw)
    if found is None:
        raise ValueError(f"no known key decrypts this version-{raw[0]} QR to records of five comma-separated fields")
    records, key = found
    names = ("name", "uid", "code", "guid", "mac")
    return {"version": raw[0], "key": key,
            "records": [dict(zip(names, (f.decode("latin1") for f in r))) for r in records]}


def _looks_like_uid(value: str) -> bool:
    return len(value) == 20 and value.isalnum() and value.isascii()


def untested_creds_from_qr(qr: str) -> list[Credentials]:
    """Candidate credentials from a version 2-4 QR, for testing on the owner's camera: each record's UID and
    its credential field as the AV password. Version 3 is expected to mark an enhanced camera (authKey
    derived), versions 2 and 4 a plain one. Unconfirmed: these formats have never been seen from a camera."""
    info = decode_untested_qr(qr)
    plain = info["version"] != 3
    return [_creds(r["uid"], r["code"], plain, r["name"]) for r in info["records"]
            if _looks_like_uid(r["uid"]) and r["code"]]


def provision_all_from_qr(qr: str) -> list[Credentials]:
    """The complete offline route: pairing QR string (v5 or v1) -> credentials for every camera in it."""
    raw = base64.b64decode("".join(qr.split()) + "===")
    if raw[:1] == b"\x01":
        # A version-1 token is a plain camera's AV password.
        return [_creds(c["uid"], c["token"], True, c["name"]) for c in decode_v1_qr(qr)
                if c["uid"] and c["token"]]
    return [_creds(c["uid"], c["av_password"], c["plain"], c["name"]) for c in decode_pairing_qr_all(qr)]


def provision_from_qr(qr: str) -> Credentials:
    """The first camera in the QR -> its LAN-direct credential set."""
    creds = provision_all_from_qr(qr)
    if not creds:
        raise ValueError("QR holds no usable camera")
    return creds[0]


def provision_from_image(path: str) -> Credentials:
    """End-to-end: a photo of the pairing QR -> the first camera's credential set."""
    return provision_from_qr(read_qr_image(path))


# --- self-test -------------------------------------------------------------------------
# Synthetic vectors (no real camera's credentials belong in this repo). The QR is built with the app-wide
# QR key above; the authKey is this module's own derivation of the made-up AV password, which was checked
# against a real camera when the derivation was worked out.
_SELFTEST_QR = ("BQBAnKyf45uQj6cMJVH0WNRYgaghpJ8gJgVv7vpkFYAp84R070RCMv02XQkQjX+dd5jaHj2tIygYhCWru7q9kj4JNg==")
_EXPECT_UID = "TESTUID0000000000001"
_EXPECT_AVPWD = "Pw0rdXyz"
_DERIV_VECTOR = ("Pw0rdXyz", "tPVrrfrL")  # AV password -> authKey

# Synthetic SoftAP PSK vectors (bssid -> psk). All values computed from the real app-wide
# SOFTAP_KEY_A/B against fabricated BSSIDs; no real camera's BSSID is in this list.
_SOFTAP_PSK_VECTORS = (
    ("02:11:22:33:AB:12", "5b2c5ad47439e36d"),
    ("02:11:22:33:AB:13", "2f938c6ce6917bd1"),  # last-nibble flip from AB:12; PSK differs
    ("02:11:22:33:AB:1F", "8c279c5c440fa4e"),
    ("02:11:22:33:AB:22", "32e2891fcd29a20"),
)
# Synthetic QRs (fabricated), built with the app-wide QR key/IV above.
# Version 5, two cameras: index 1 enhanced (type 5), index 2 plain (type 4).
_SELFTEST_V5_MULTI_QR = ("BQBxmvmttMi/5Pq/xStXr6LlfNWNfGUlIOWjBgvTnSCdbL+wvCci64x+hQKQIaGzl0AR92k521rJW3kZ8yyco50v"
                         "1bX/2qo4TlWFxSDFSFb2jrgTOkWtp+46IvQIiY9WBxdKFuLiWHjhFa3uqC7mIQE4oPxQJMt0tlBbYT9cg/isDZY=")
# Version 1, two cameras: 8-char tokens are the AV passwords of plain cameras.
_SELFTEST_V1_QR = ("AV9CTHbs9uYqrsCWjQlhQ11bqghEzSpBAYJ9aj6/n9TVGUmSXuXkqffEEKbASGvzuyNd2YGYEqctlX9K"
                   "GDo8q2nJyncaY2xKR1YjY6QFpcNtvyOMXXqJVrdk5ULGK7Wfj3M=")


def _selftest() -> int:
    ok = True

    ak = derive_authkey(_DERIV_VECTOR[0])
    print(f"[derive] HKDF({_DERIV_VECTOR[0]}) = {ak}  (expect {_DERIV_VECTOR[1]})",
          "OK" if ak == _DERIV_VECTOR[1] else "FAIL")
    ok &= ak == _DERIV_VECTOR[1]

    d = decode_pairing_qr(_SELFTEST_QR)
    print(f"[qr] uid={d['uid']} avpwd={d['av_password']} name={d['name']} mac={d['mac']}")
    uid_ok = d["uid"] == _EXPECT_UID
    pwd_ok = d["av_password"] == _EXPECT_AVPWD
    print(f"[qr] UID {'OK' if uid_ok else 'FAIL'}, AV-pwd {'OK' if pwd_ok else 'FAIL'}")
    ok &= uid_ok and pwd_ok

    c = provision_from_qr(_SELFTEST_QR)
    print(f"[provision] {c.uid} / {c.account} / {c.av_password} / authkey={c.authkey}")
    ak_b62 = all(ch in _BASE62 for ch in c.authkey) and len(c.authkey) == 8
    print(f"[provision] authkey well-formed base62x8: {'OK' if ak_b62 else 'FAIL'}")
    ok &= ak_b62

    ok &= not c.plain and c.authkey != ""

    multi = provision_all_from_qr(_SELFTEST_V5_MULTI_QR)
    print(f"[v5 multi] {[(m.uid, m.plain, bool(m.authkey)) for m in multi]}")
    ok &= ([m.uid for m in multi] == ["TESTUID0000000000001", "TESTUID0000000000002"]
           and [m.plain for m in multi] == [False, True]
           and multi[0].authkey == derive_authkey(multi[0].av_password) and multi[1].authkey == ""
           and "VTECH_PLAIN=1" in multi[1].as_env() and "VTECH_AUTHKEY" not in multi[1].as_env()
           and "VTECH_AUTHKEY=" in multi[0].as_env())

    i5 = inspect_qr(_SELFTEST_V5_MULTI_QR)
    print(f"[inspect] v5 -> version={i5['version']} verdict={i5['verdict']} provisionable={i5['provisionable']} "
          f"modes={[c['mode'] for c in i5['cameras']]}")
    ok &= i5["version"] == 5 and i5["provisionable"] and [c["mode"] for c in i5["cameras"]] == ["enhanced", "plain"]

    i1 = inspect_qr(_SELFTEST_V1_QR)
    v1_uids = [c["uid"] for c in i1["cameras"]]
    print(f"[inspect] v1 -> version={i1['version']} verdict={i1['verdict']} "
          f"provisionable={i1['provisionable']} uids={v1_uids}")
    ok &= (i1["version"] == 1 and i1["provisionable"] and i1["verdict"] == "v1-plain"
           and v1_uids == ["TESTUID0000000000001", "TESTUID0000000000002"])
    v1 = provision_all_from_qr(_SELFTEST_V1_QR)
    print(f"[v1] {[(m.uid, m.plain, repr(m.authkey)) for m in v1]}")
    ok &= all(m.plain and m.authkey == "" and len(m.av_password) == 8 for m in v1) and len(v1) == 2

    try:
        for bssid, expect in _SOFTAP_PSK_VECTORS:
            got = derive_softap_psk(bssid)
            tag = "OK" if got == expect else "FAIL"
            print(f"[softap] {bssid} -> {got}  (expect {expect})  {tag}")
            ok &= got == expect
    except RuntimeError as exc:
        print(f"[softap] skipped: {exc}")

    print("\nSELFTEST", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    import argparse
    import sys

    ap = argparse.ArgumentParser(description="VTech RM5754HD offline credential provisioning")
    ap.add_argument("--qr", help="pairing-QR text (base64) to provision from")
    ap.add_argument("--image", help="photo of the pairing QR to provision from (needs pyzbar/opencv)")
    ap.add_argument("--uid", help="with --qr/--image: provision only the camera with this UID")
    ap.add_argument("--avpwd", help="derive authKey from this AV password only")
    ap.add_argument("--softap-psk", metavar="BSSID",
                    help="derive the camera's SoftAP WPA2-PSK from a scanned BSSID")
    ap.add_argument("--inspect", action="store_true",
                    help="classify the QR and describe its structure with every value masked, instead of provisioning")
    ap.add_argument("--selftest", action="store_true", help="run built-in known-vector self-test")
    ap.add_argument("--env", action="store_true", help="print as VTECH_* exports")
    ap.add_argument("--untested", action="store_true",
                    help="with --qr/--image: take candidate credentials from a version 2-4 QR, a format never "
                         "seen from a camera (unconfirmed: for testing on your own camera only)")
    a = ap.parse_args()

    if a.selftest:
        sys.exit(_selftest())
    if a.inspect:
        text = a.qr or (read_qr_image(a.image) if a.image else None)
        if not text:
            ap.error("--inspect needs --qr TEXT or --image FILE")
        print(format_inspection(inspect_qr(text)))
        sys.exit(0)
    if a.avpwd:
        print(derive_authkey(a.avpwd))
        sys.exit(0)
    if a.softap_psk:
        print(derive_softap_psk(a.softap_psk))
        sys.exit(0)
    if a.qr or a.image:
        text = a.qr or read_qr_image(a.image)
        if a.untested:
            try:
                creds = untested_creds_from_qr(text)
            except ValueError as err:
                ap.error(str(err))
            if not creds:
                ap.error("the QR has no record with a UID-shaped field and a credential")
            print("# candidate credentials from a version 2-4 QR: unconfirmed, for testing on your own camera")
        else:
            creds = provision_all_from_qr(text)
        if a.uid:
            creds = [c for c in creds if c.uid == a.uid]
            if not creds:
                ap.error(f"no camera with UID {a.uid} in the QR")
        elif len(creds) > 1 and a.env:
            ap.error("the QR holds several cameras: " + ", ".join(c.uid for c in creds)
                     + "; choose one with --uid UID")
        for c in creds:
            mode = "plain" if c.plain else "enhanced"
            print(c.as_env() if a.env else f"# {mode}\n{c}")
        sys.exit(0)
    ap.print_help()
