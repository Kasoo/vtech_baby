"""The compatibility report a failed (or untested) pairing shows, for the user to paste into an issue.

It describes the pairing QR and the connection attempt by shape only: version byte, lengths, record
types, field counts, character classes, masked fields, error kinds and codes. It never contains a value
from the QR (UID, AV password, name, MAC) or the QR text itself. A masked field keeps its layout and
punctuation with each letter as A or a and each digit as 9, so `VTECH_5754_ab12` reads `AAAAA_9999_aa99`.
"""
from __future__ import annotations

import base64
import binascii
import re

from . import provision

_B64 = re.compile(r"[A-Za-z0-9+/=]+")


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


def _decrypt(ct: bytes) -> bytes | None:
    try:
        return provision._decrypt(ct)
    except provision.InvalidQr:
        return None


def _tlv(pt: bytes) -> dict[int, list[tuple[int, int]]] | None:
    """The plaintext as `<camera index><type><len><value>` records, if it parses as such: camera index
    -> [(type, length)]. None if it doesn't look like TLV."""
    out: dict[int, list[tuple[int, int]]] = {}
    i = 0
    while i + 3 <= len(pt):
        idx, typ, ln = pt[i], pt[i + 1], pt[i + 2]
        if typ == 0:
            break                                     # the zero padding
        if idx > 16 or typ > 32 or i + 3 + ln > len(pt):
            return None
        out.setdefault(idx, []).append((typ, ln))
        i += 3 + ln
    if not out or any(pt[i:]):
        return None
    return out


def _shape(pt: bytes) -> str:
    """How a decrypted plaintext looks."""
    body = pt.rstrip(b"\x00")
    if _tlv(pt):
        return "TLV records"
    if body and all(0x20 <= b <= 0x7E for b in body):
        return f"ASCII, {body.count(b',') + 1} comma-separated fields" if b"," in body else "ASCII"
    return "binary (not TLV or ASCII: a different key, or not this envelope)"


def _v5_lines(raw: bytes) -> list[str]:
    lines = []
    if len(raw) < 3:
        return ["header: too short for a version-5 header (3 bytes)"]
    declared, ct = int.from_bytes(raw[1:3], "big"), raw[3:]
    lines.append(f"header: length field {declared}; ciphertext {len(ct)} bytes; "
                 f"block aligned {'yes' if len(ct) % 16 == 0 else 'no'}")
    if len(ct) < declared:
        lines.append("note: ciphertext shorter than the length field: the text looks cut short")
    pt = _decrypt(ct)
    if pt is None:
        return lines
    lines.append(f"plaintext: {_shape(pt)}")
    records: dict[int, dict[int, bytes]] = {}
    i = 0
    while i + 3 <= len(pt):
        idx, typ, ln = pt[i], pt[i + 1], pt[i + 2]
        if typ == 0 or i + 3 + ln > len(pt):
            break
        records.setdefault(idx, {})[typ] = pt[i + 3:i + 3 + ln]
        i += 3 + ln
    lines.append(f"cameras in QR: {len(records)}")
    known = {provision.TLV_NAME, provision.TLV_UID, provision.TLV_PWD_PLAIN, provision.TLV_PWD_ENHANCED,
             provision.TLV_MAC, provision.TLV_UNSUPPORTED}
    for n, (idx, f) in enumerate(records.items(), 1):
        types = " ".join(f"{t}:{len(v)}" for t, v in sorted(f.items()))
        lines.append(f"camera {n}: index {idx}; types (type:length) {types}")
        parts = []
        if provision.TLV_UID in f:
            parts.append(f"uid {_field(f[provision.TLV_UID])}")
        else:
            parts.append("uid missing")
        if provision.TLV_PWD_PLAIN in f and provision.TLV_PWD_ENHANCED in f:
            parts.append("password: both type 4 (plain) and type 5 (enhanced); enhanced used")
        elif provision.TLV_PWD_ENHANCED in f:
            parts.append(f"password type 5 (enhanced) {_field(f[provision.TLV_PWD_ENHANCED])}")
        elif provision.TLV_PWD_PLAIN in f:
            parts.append(f"password type 4 (plain) {_field(f[provision.TLV_PWD_PLAIN])}")
        else:
            parts.append("password missing")
        if provision.TLV_NAME in f:
            parts.append(f"name has VTECH_ {'yes' if b'VTECH_' in f[provision.TLV_NAME] else 'no'}")
        if provision.TLV_UNSUPPORTED in f:
            parts.append(f"flagged unsupported model (type 8, {_field(f[provision.TLV_UNSUPPORTED])})")
        unknown = sorted(set(f) - known)
        if unknown:
            parts.append(f"unknown types {' '.join(str(t) for t in unknown)}")
        lines.append(f"camera {n}: " + "; ".join(parts))
        lines.append(f"camera {n}: masked " + " ".join(f"{t}={_mask(v)}" for t, v in sorted(f.items())))
    return lines


def _v1_lines(raw: bytes) -> list[str]:
    if len(raw) < 2:
        return ["header: too short for a version-1 header (2 bytes)"]
    declared, ct = raw[1], raw[2:]
    lines = [f"header: length field {declared}; ciphertext {len(ct)} bytes; "
             f"block aligned {'yes' if len(ct) % 16 == 0 else 'no'}"]
    if len(ct) < declared:
        lines.append("note: ciphertext shorter than the length field: the text looks cut short")
    pt = _decrypt(ct)
    if pt is None:
        return lines
    lines.append(f"plaintext: {_shape(pt)}")
    body = pt.rstrip(b"\x00")
    if not body or not all(0x20 <= b <= 0x7E for b in body):
        return lines
    parts = body.split(b",")
    lines.append(f"masked: {_mask(body)}")
    lines.append(f"fields: {len(parts)} ({'a multiple of 4' if len(parts) % 4 == 0 else 'not a multiple of 4'})")
    for n, i in enumerate(range(0, len(parts) - len(parts) % 4, 4), 1):
        idx, name, uid, token = parts[i:i + 4]
        lines.append(f"camera {n}: idx {_field(idx)}; name has VTECH_ {'yes' if b'VTECH_' in name else 'no'}; "
                     f"uid {_field(uid)}; token {_field(token)}")
    return lines


def _unknown_lines(raw: bytes) -> list[str]:
    """An unknown version byte: try the known envelope with each header size."""
    lines = []
    for header in (1, 2, 3):
        ct = raw[header:]
        if not ct or len(ct) % 16:
            lines.append(f"try header {header} bytes: ciphertext {len(ct)} bytes, not block aligned")
            continue
        pt = _decrypt(ct)
        lines.append(f"try header {header} bytes: plaintext {_shape(pt) if pt is not None else 'none'}")
        records = _tlv(pt) if pt is not None else None
        body = pt.rstrip(b"\x00") if pt is not None else b""
        if records:
            values: dict[int, list[str]] = {}
            i = 0
            while pt is not None and i + 3 <= len(pt) and pt[i + 1]:
                idx, typ, ln = pt[i], pt[i + 1], pt[i + 2]
                values.setdefault(idx, []).append(f"{typ}={_mask(pt[i + 3:i + 3 + ln])}")
                i += 3 + ln
            lines.append(f"try header {header} bytes: records (camera index: type=masked) " + "; ".join(
                f"{idx}: " + " ".join(v) for idx, v in values.items()))
        elif body and all(0x20 <= b <= 0x7E for b in body):
            lines.append(f"try header {header} bytes: masked {_mask(body)}")
    return lines


def qr_lines(text: str) -> list[str]:
    """The QR part of the report. Never raises."""
    compact = "".join(text.split())
    lines = [f"input: {len(text)} characters ({len(compact)} without whitespace)"]
    if not compact:
        return lines + ["input: empty"]
    if not _B64.fullmatch(compact):
        return lines + [f"base64: no; the text looks like {_text_kind(text)}"]
    try:
        raw = base64.b64decode(compact + "===")
    except (binascii.Error, ValueError):
        return lines + ["base64: no (does not decode)"]
    lines.append(f"base64: yes; {len(raw)} bytes")
    if not raw:
        return lines
    ver = raw[0]
    if ver == provision.QR_VERSION:
        lines.append("version: 0x05 (known: TLV records)")
        lines += _v5_lines(raw)
    elif ver == provision.QR_VERSION_V1:
        lines.append("version: 0x01 (known: comma-separated)")
        lines += _v1_lines(raw)
    else:
        lines.append(f"version: 0x{ver:02x} (unknown)")
        lines += _unknown_lines(raw)
    try:
        found = provision.cameras(text)
        modes = ", ".join("plain" if c.plain else "enhanced" for c in found)
        lines.append(f"decode: ok, {len(found)} camera(s): {modes}")
    except provision.InvalidQr as err:
        lines.append(f"decode: failed ({type(err).__name__}: {err})")
    except Exception as err:                         # the report must never fail
        lines.append(f"decode: crashed ({type(err).__name__})")
    return lines


def connect_lines(*, source: str, tried_plain: bool, plain: bool | None = None, error: Exception | None = None,
                  model: str | None = None, firmware: str | None = None, path: str | None = None) -> list[str]:
    """The connection part: the credentials' source, the mode tried, and the outcome."""
    lines = [f"credentials: {source}",
             f"connect: first tried {'plain (no key)' if tried_plain else 'enhanced (authKey + DTLS)'}"]
    if plain is not None and plain != tried_plain:
        lines.append("connect: the camera refused key authentication (-69); retried plain")
    if error is None:
        lines.append(f"connect: ok; mode {'plain' if plain else 'enhanced'}; path {path or 'unknown'}")
        lines.append(f"camera: model {model or 'unknown'}; firmware {firmware or 'unknown'}")
    else:
        kind = getattr(error, "kind", None) or "-"
        detail = getattr(error, "detail", None) or "-"
        code = getattr(error, "code", None)
        lines.append(f"connect: failed; {type(error).__name__}; step {getattr(error, 'call', None) or '-'}; "
                     f"kind {kind}; detail {detail}; code {code if code is not None else '-'}")
        if plain is not None:
            lines.append(f"connect: mode at failure {'plain' if plain else 'enhanced'}")
    return lines


def render(versions: str, sections: list[list[str]]) -> str:
    """The report as one monospace block."""
    body = ["VTech compatibility report", "values masked: letters as A/a, digits as 9, binary as its length",
            versions]
    for section in sections:
        if section:
            body.append("")
            body.extend(section)
    return "\n".join(body)
