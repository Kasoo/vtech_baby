"""The kit client's --inspect (docs/vtech-lan-kit/client/vtech_provision.py), on synthetic QRs: its
verdicts, and that its QR report matches the integration's compatibility report line for line."""
import base64
import re
import struct

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from test_provision import FIELDS, V1_CAMERAS, V5_CAMERAS, _kit, make_qr, make_qr_cameras, make_v1_qr
from test_report import assert_no_secrets, encrypt
from vtech_lan import report

kit = _kit("vtech_provision")

NO_CREDENTIALS = [(0, [(7, bytes(6)), (8, b"5766")]), (1, [(7, bytes(6))])]


def qr_cameras_with(key, cameras):
    pt = b"".join(bytes([idx, t, len(v)]) + v for idx, fields in cameras for t, v in fields)
    pt += b"\x00" * (-len(pt) % 16)
    enc = Cipher(algorithms.AES(key), modes.CBC(kit.QR_AES_IV)).encryptor()
    return base64.b64encode(bytes([0x05]) + struct.pack(">H", len(pt)) + enc.update(pt) + enc.finalize()).decode()


def comparable(lines):
    """Drop what only one side prints: the kit's key, the integration's decode outcome."""
    return [re.sub(r"; key \S+$", "", line) for line in lines if not line.startswith(("key:", "decode:"))]


@pytest.mark.parametrize("qr", [
    make_qr(FIELDS),
    make_qr_cameras(V5_CAMERAS),
    make_qr_cameras(NO_CREDENTIALS),
    make_qr([(3, b"TESTUID0000000000001"), (9, b"Pw0rdXyz")]),
    make_qr(FIELDS)[:-8],
    make_v1_qr(V1_CAMERAS),
    base64.b64encode(b"\x09\x00" + encrypt(b"\x00\x03\x04abcd")).decode(),
    base64.b64encode(b"\x07" + encrypt(b"1,VTECH_X,TESTUID0000000000001,Tok3nAB1")).decode(),
    "WIFI:S:home;T:WPA;P:secret;;",
    "",
])
def test_report_matches_the_integration(qr):
    assert comparable(kit.qr_report_lines(qr)) == comparable(report.qr_lines(qr))


def test_v5_ok():
    info = kit.inspect_qr(make_qr(FIELDS))
    assert info["verdict"] == "v5-ok" and info["provisionable"]
    assert "key: VT" in info["report"]


def test_v5_no_credentials():
    info = kit.inspect_qr(make_qr_cameras(NO_CREDENTIALS))
    assert info["verdict"] == "v5-no-credentials" and not info["provisionable"]
    assert "decrypts with the VT key and lists 2 camera(s)" in info["detail"]
    text = kit.format_inspection(info)
    assert "camera 1: uid missing; password missing" in text
    assert "camera 1: masked 7=<6 bytes binary> 8=9999" in text


def test_v5_under_the_lf_key():
    info = kit.inspect_qr(qr_cameras_with(kit.QR_AES_KEY_LF, V5_CAMERAS))
    assert info["verdict"] == "v5-ok" and len(info["cameras"]) == 2
    assert "key: LF" in info["report"]


def test_v5_lf_key_no_credentials():
    info = kit.inspect_qr(qr_cameras_with(kit.QR_AES_KEY_LF, NO_CREDENTIALS))
    assert info["verdict"] == "v5-no-credentials"
    assert "decrypts with the LF key" in info["detail"]


def test_v5_no_known_key():
    qr = base64.b64encode(b"\x05\x00\x20" + bytes(range(1, 33))).decode()
    info = kit.inspect_qr(qr)
    assert info["verdict"] == "v5-malformed"
    assert "key: none of the known keys gives TLV records or text" in info["report"]


def test_unprovisionable_output_holds_no_values():
    for qr in (make_qr_cameras(NO_CREDENTIALS), make_qr([(3, b"TESTUID0000000000001"), (9, b"Pw0rdXyz")])):
        assert_no_secrets(kit.format_inspection(kit.inspect_qr(qr)))
