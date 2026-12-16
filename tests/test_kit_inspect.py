"""The kit client's --inspect (docs/vtech-lan-kit/client/vtech_provision.py), on synthetic QRs: its
verdicts, and that its QR report matches the integration's compatibility report line for line."""
import base64
import re
import struct

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from test_provision import (CSV_RECORD, FIELDS, V1_CAMERAS, V5_CAMERAS, _kit, encrypt_qr, make_qr, make_qr_cameras,
                            make_v1_qr)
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
    """Drop what only the integration prints: its decode outcome."""
    return [line for line in lines if not line.startswith("decode:")]


def csv_qr(version, records, key, iv, declared=None):
    pt = b"|".join(records)
    return encrypt_qr(bytes([version]) + struct.pack(">H", len(pt) if declared is None else declared), pt, key, iv)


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
    csv_qr(3, [CSV_RECORD], kit.QR_V3_KEY, kit.QR_V3_IV),
    csv_qr(2, [CSV_RECORD, CSV_RECORD], kit.QR_AES_KEY_LF, kit.QR_AES_IV),
    base64.b64encode(bytes([4, 0, 16]) + bytes(range(16))).decode(),
    qr_cameras_with(kit.QR_AES_KEY_LF, V5_CAMERAS),
    make_qr_cameras([(0, FIELDS), (0, [(40, b"x")])]),
    encrypt_qr(b"\x05\x00\x40", b"".join(bytes([0, t, len(v)]) + v for t, v in FIELDS) + b"\x01",
               kit.QR_AES_KEY_VT, kit.QR_AES_IV),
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
    assert "key: none of VT, LF gives TLV records" in info["report"]


def test_unprovisionable_output_holds_no_values():
    for qr in (make_qr_cameras(NO_CREDENTIALS), make_qr([(3, b"TESTUID0000000000001"), (9, b"Pw0rdXyz")])):
        assert_no_secrets(kit.format_inspection(kit.inspect_qr(qr)))


@pytest.mark.parametrize("version, key, iv, mode", [
    (3, kit.QR_V3_KEY, kit.QR_V3_IV, "enhanced"),
    (2, kit.QR_AES_KEY_VT, kit.QR_AES_IV, "plain"),
    (4, kit.QR_AES_KEY_LF, kit.QR_AES_IV, "plain"),
])
def test_untested_versions(version, key, iv, mode):
    qr = csv_qr(version, [CSV_RECORD], key, iv)
    info = kit.inspect_qr(qr)
    assert info["verdict"] == f"v{version}-untested" and not info["provisionable"] and info["untested"]
    assert f"{'an enhanced' if mode == 'enhanced' else 'a plain'}-mode camera" in info["detail"]
    assert info["cameras"] == [{"uid": "TESTUID0000000000004", "name": "VTECH_5766_dddd",
                                "mode": f"{mode} (expected)"}]
    text = kit.format_inspection(info)
    assert "--untested --uid <UID> --env" in text and "vtech-link probe <UID>" in text
    assert "QR report" in text and "{" not in text
    c, = kit.untested_creds_from_qr(qr)
    assert (c.uid, c.av_password, c.plain) == ("TESTUID0000000000004", "Cr3dXyzW", mode == "plain")
    assert c.authkey == ("" if mode == "plain" else kit.derive_authkey("Cr3dXyzW"))


def test_untested_version_that_does_not_decrypt():
    info = kit.inspect_qr(base64.b64encode(bytes([3, 0, 16]) + bytes(range(16))).decode())
    assert info["verdict"] == "v3-malformed" and not info.get("untested")
    with pytest.raises(ValueError):
        kit.untested_creds_from_qr(base64.b64encode(bytes([3, 0, 16]) + bytes(range(16))).decode())


def test_untested_is_never_provisioned():
    with pytest.raises(Exception):
        kit.provision_all_from_qr(csv_qr(3, [CSV_RECORD], kit.QR_V3_KEY, kit.QR_V3_IV))
