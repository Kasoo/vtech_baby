"""The compatibility report (vtech_lan/report.py), on synthetic QRs: what it says about each shape of QR,
and that it never carries a value from the QR."""
import base64
import struct

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from test_provision import FIELDS, V1_CAMERAS, V5_CAMERAS, make_qr, make_qr_cameras, make_v1_qr
from vtech_lan import provision, report
from vtech_lan.errors import AuthFailed

SECRETS = [b"TESTUID0000000000001", b"TESTUID0000000000002", b"Pw0rdXyz", b"Pl4inPwd", b"Tok3nAB1",
           b"Tok3nCD2", b"VTECH_5754", b"VTECH_5764", b"0011223344"]


def text_of(qr):
    return "\n".join(report.qr_lines(qr))


def assert_no_secrets(text):
    for s in SECRETS:
        assert s.decode() not in text, s
    assert "00:11:22" not in text


def encrypt(pt):
    pt += b"\x00" * (-len(pt) % 16)
    enc = Cipher(algorithms.AES(provision.QR_AES_KEY), modes.CBC(provision.QR_AES_IV)).encryptor()
    return enc.update(pt) + enc.finalize()


def test_v5_enhanced():
    t = text_of(make_qr(FIELDS))
    assert "version: 0x05 (known" in t
    assert "plaintext: TLV records" in t
    assert "camera 1: index 0; types (type:length) 2:15 3:20 5:8 7:6" in t
    assert "uid 20 alnum; password type 5 (enhanced) 8 alnum; name has VTECH_ yes" in t
    assert "camera 1: masked 2=AAAAA_9999_aaaa 3=AAAAAAA9999999999999 5=Aa9aaAaa 7=<6 bytes binary>" in t
    assert "decode: ok, 1 camera(s): enhanced" in t
    assert_no_secrets(t)


def test_v5_mixed_cameras_unsupported_and_unknown_type():
    cams = V5_CAMERAS + [(2, [(3, b"TESTUID0000000000002"), (8, b"\x01")]),
                         (3, [(3, b"TESTUID0000000000001"), (6, b"Pw0rdXyz")])]
    t = text_of(make_qr_cameras(cams))
    assert "cameras in QR: 4" in t
    assert "password type 4 (plain) 8 alnum" in t
    assert "model (type 8) 1 binary" in t
    assert "password missing; unknown types 6" in t
    assert "decode: ok, 2 camera(s): enhanced, plain; skipped: camera 3 (no_credentials), " \
           "camera 4 (no_credentials)" in t
    assert_no_secrets(t)


def test_v5_without_a_password_fails_and_says_why():
    t = text_of(make_qr([(3, b"TESTUID0000000000001"), (9, b"Pw0rdXyz")]))
    assert "unknown types 9" in t and "decode: no credentials (1 of 1 camera(s)" in t
    assert_no_secrets(t)


def test_v5_cut_short():
    qr = make_qr(FIELDS)
    raw = base64.b64decode(qr)[:-16]
    t = text_of(base64.b64encode(raw).decode())
    assert "ciphertext shorter than the length field" in t


def test_v1():
    t = text_of(make_v1_qr(V1_CAMERAS))
    assert "version: 0x01 (known" in t
    assert "plaintext: ASCII, 8 comma-separated fields" in t
    assert "fields: 8 (a multiple of 4)" in t
    assert ("masked: 9,AAAAA_9999_aaaa,AAAAAAA9999999999999,Aaa9aAA9,"
            "9,AAAAA_9999_aa99,AAAAAAA9999999999999,Aaa9aAA9") in t
    assert "camera 2: idx 1 alnum; name has VTECH_ yes; uid 20 alnum; token 8 alnum" in t
    assert "decode: ok, 2 camera(s): plain, plain" in t
    assert_no_secrets(t)


def test_v1_wrong_shape():
    pt = b"1,VTECH_5764_abcd,TESTUID0000000000001"
    qr = base64.b64encode(bytes([0x01, len(pt)]) + encrypt(pt)).decode()
    t = text_of(qr)
    assert "fields: 3 (not a multiple of 4)" in t and "decode: failed" in t
    assert_no_secrets(t)


def test_unknown_version_tries_each_header():
    pt = bytes([0, 3, 20]) + b"TESTUID0000000000001"
    qr = base64.b64encode(bytes([0x07, 0, len(pt)]) + encrypt(pt)).decode()
    t = text_of(qr)
    assert "version: 0x07 (unknown)" in t
    assert "try header 3 bytes, key VT: records (camera index: type=masked) 0: 3=AAAAAAA9999999999999" in t
    assert "try header 1 bytes: ciphertext" in t
    assert_no_secrets(t)


def test_unknown_version_with_csv_payload():
    pt = b"1,VTECH_5764_abcd,TESTUID0000000000001,Tok3nAB1"
    qr = base64.b64encode(bytes([0x06, len(pt)]) + encrypt(pt)).decode()
    t = text_of(qr)
    assert "try header 2 bytes, key VT: masked 9,AAAAA_9999_aaaa,AAAAAAA9999999999999,Aaa9aAA9" in t
    assert_no_secrets(t)


@pytest.mark.parametrize(("text", "kind"), [
    ("WIFI:S:home;T:WPA;P:secret;;", "a Wi-Fi QR"),
    ("https://example.com/app", "a URL"),
    ('{"uid": "x"}', "JSON"),
    ("hello, there!", "text"),
])
def test_not_base64(text, kind):
    t = text_of(text)
    assert f"base64: no; the text looks like {kind}" in t
    assert "secret" not in t and "home" not in t


def test_empty():
    assert "input: empty" in text_of("   ")


def test_connect_lines_fallback_and_failure():
    ok = report.connect_lines(source="pairing QR", tried_plain=False, plain=True, model="RM5754",
                              firmware="1.2.3", path="lan")
    assert "connect: the camera refused key authentication (-69); retried plain" in ok
    assert "connect: ok; mode plain; path lan" in ok
    err = AuthFailed("connect failed (iotc_rejected: auth_key)", call="connect", code=-68,
                     kind="iotc_rejected", detail="auth_key")
    bad = report.connect_lines(source="pairing QR", tried_plain=True, plain=True, error=err)
    assert ("connect: failed; AuthFailed; step connect; kind iotc_rejected; detail auth_key; code -68"
            in bad)


def test_render():
    text = report.render("integration 0.4.0; vtech-link 0.4.0", [["outcome: invalid_qr"], [], ["a: b"]])
    assert text == ("VTech compatibility report\nvalues masked: letters as A/a, digits as 9, binary as its length\n"
                    "integration 0.4.0; vtech-link 0.4.0\n\noutcome: invalid_qr\n\na: b")


def test_v5_model_names_only():
    """A QR that lists cameras by model name only: which key decrypted it, and that it carries no credentials."""
    t = text_of(make_qr_cameras([(0, [(8, b"RM5766V2")]), (1, [(8, b"RM5766V2")])]))
    assert "key: VT" in t and "cameras in QR: 2" in t
    assert "camera 2: uid missing; password missing; model (type 8) 8 alnum" in t
    assert "camera 1: masked 8=AA9999A9" in t
    assert "decode: no credentials (2 of 2 camera(s) without a UID and password)" in t


def test_v5_repeated_type_is_flagged():
    spliced = (0, [(3, b"TESTUID0000000000002"), (4, b"Pl4inPwd")])
    t = text_of(make_qr_cameras([V5_CAMERAS[0], spliced]))
    assert "repeats types 3" in t and "decode: failed (InvalidQr" in t
    assert_no_secrets(t)


def test_lf_key_is_named():
    from test_provision import encrypt_qr
    pt = b"".join(bytes([0, t, len(v)]) + v for t, v in FIELDS)
    t = text_of(encrypt_qr(bytes([5]) + struct.pack(">H", len(pt)), pt, provision.QR_AES_KEY_LF, provision.QR_AES_IV))
    assert "key: LF" in t and "decode: ok, 1 camera(s): enhanced" in t
    assert_no_secrets(t)


def test_untested_version():
    from test_provision import CSV_RECORD, encrypt_qr
    t = text_of(encrypt_qr(bytes([3]) + struct.pack(">H", len(CSV_RECORD)), CSV_RECORD,
                           provision.QR_V3_KEY, provision.QR_V3_IV))
    assert "version: 0x03 (expected comma-separated records; never seen from a camera)" in t
    assert "key: v3" in t and "records: 1, 5 fields each" in t
    assert "record 1: masked AAAAA_9999_aaaa,AAAAAAA9999999999999,Aa9aAaaA,9999999999999999,999999999999" in t
    assert "decode: version 3, not supported (decrypted with the v3 key, 1 record(s))" in t
    for secret in (b"TESTUID0000000000004", b"Cr3dXyzW", b"VTECH_5766"):
        assert secret.decode() not in t
