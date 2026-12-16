"""Pairing-QR provisioning (docs/vtech-lan-kit/docs/05-provisioning.md), on synthetic QRs only.

Parity with the kit's reference implementation is checked by importing it from the kit.
"""
import base64
import importlib.util
import os
import struct
import sys

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from vtech_lan import provision
from vtech_lan.provision import InvalidQr

KIT_CLIENT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "vtech-lan-kit", "client")


def _kit(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(KIT_CLIENT, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses resolve their module by name
    spec.loader.exec_module(mod)
    return mod


def make_qr(fields, version=0x05):
    pt = b"".join(b"\x00" + bytes([t, len(v)]) + v for t, v in fields)
    pt += b"\x00" * (-len(pt) % 16)
    enc = Cipher(algorithms.AES(provision.QR_AES_KEY), modes.CBC(provision.QR_AES_IV)).encryptor()
    ct = enc.update(pt) + enc.finalize()
    return base64.b64encode(bytes([version]) + struct.pack(">H", len(pt)) + ct).decode()


FIELDS = [(2, b"VTECH_5754_test"), (3, b"TESTUID0000000000001"), (5, b"Pw0rdXyz"),
          (7, bytes.fromhex("0011223344ff"))]


def make_v1_qr(cameras):
    """A synthetic version-1 QR: [0x01][len:1][AES-CBC CSV], four fields per camera."""
    pt = ",".join(f"{i + 1},{name},{uid},{tok}" for i, (name, uid, tok) in enumerate(cameras)).encode()
    padded = pt + b"\x00" * (-len(pt) % 16)
    enc = Cipher(algorithms.AES(provision.QR_AES_KEY), modes.CBC(provision.QR_AES_IV)).encryptor()
    ct = enc.update(padded) + enc.finalize()
    return base64.b64encode(bytes([0x01, len(pt) & 0xFF]) + ct).decode()


V1_CAMERAS = [("VTECH_5764_abcd", "TESTUID0000000000001", "Tok3nAB1"),
              ("VTECH_5764_ef01", "TESTUID0000000000002", "Tok3nCD2")]


def test_provision_roundtrip():
    c = provision.provision(make_qr(FIELDS))
    assert (c.uid, c.av_password, c.account) == ("TESTUID0000000000001", "Pw0rdXyz", "admin")
    assert c.name == "VTECH_5754_test" and c.mac == "00:11:22:33:44:ff"
    assert c.authkey == provision.derive_authkey("Pw0rdXyz")
    assert len(c.authkey) == 8 and c.authkey.isalnum()


def test_whitespace_and_line_breaks_tolerated():
    qr = make_qr(FIELDS)
    assert provision.provision(" " + qr[:20] + "\n" + qr[20:] + "\n").uid == "TESTUID0000000000001"


@pytest.mark.parametrize("text", ["", "not base64 !!!", base64.b64encode(b"\x05\x00\x10short").decode()])
def test_garbage_rejected(text):
    with pytest.raises(InvalidQr):
        provision.provision(text)


def test_wrong_version_rejected():
    with pytest.raises(InvalidQr, match="version"):
        provision.provision(make_qr(FIELDS, version=0x03))


def test_v1_qr_is_a_plain_camera_first_record():
    c = provision.provision(make_v1_qr(V1_CAMERAS))
    assert (c.uid, c.av_password, c.authkey, c.plain) == ("TESTUID0000000000001", "Tok3nAB1", "", True)
    assert c.name == "VTECH_5764_abcd"


def test_v1_qr_lists_every_camera():
    found = provision.cameras(make_v1_qr(V1_CAMERAS))
    assert [(c.uid, c.av_password, c.plain) for c in found] == [
        ("TESTUID0000000000001", "Tok3nAB1", True), ("TESTUID0000000000002", "Tok3nCD2", True)]


def test_provision_picks_by_uid():
    c = provision.provision(make_v1_qr(V1_CAMERAS), uid="TESTUID0000000000002")
    assert (c.uid, c.av_password) == ("TESTUID0000000000002", "Tok3nCD2")
    with pytest.raises(KeyError):
        provision.provision(make_v1_qr(V1_CAMERAS), uid="TESTUID0000000000009")


def make_qr_cameras(cameras):
    """A synthetic version-5 QR with several cameras: [(index, fields)]."""
    pt = b"".join(bytes([idx, t, len(v)]) + v for idx, fields in cameras for t, v in fields)
    pt += b"\x00" * (-len(pt) % 16)
    enc = Cipher(algorithms.AES(provision.QR_AES_KEY), modes.CBC(provision.QR_AES_IV)).encryptor()
    ct = enc.update(pt) + enc.finalize()
    return base64.b64encode(bytes([0x05]) + struct.pack(">H", len(pt)) + ct).decode()


V5_CAMERAS = [
    (0, [(2, b"VTECH_5754_aaaa"), (3, b"TESTUID0000000000001"), (5, b"Pw0rdXyz"), (7, b"\x00\x11\x22\x33\x44\x55")]),
    (1, [(2, b"VTECH_5754_bbbb"), (3, b"TESTUID0000000000002"), (4, b"Pl4inPwd")]),
]


def test_v5_qr_with_several_cameras_and_both_modes():
    a, b = provision.cameras(make_qr_cameras(V5_CAMERAS))
    assert (a.uid, a.av_password, a.authkey, a.plain, a.mac) == (
        "TESTUID0000000000001", "Pw0rdXyz", provision.derive_authkey("Pw0rdXyz"), False, "00:11:22:33:44:55")
    assert (b.uid, b.av_password, b.authkey, b.plain, b.name) == (
        "TESTUID0000000000002", "Pl4inPwd", "", True, "VTECH_5754_bbbb")


def test_v5_model_name_is_not_a_credential():
    """Type 8 is the model name: a camera that also has a UID and a password is provisioned."""
    c, = provision.cameras(make_qr_cameras([(0, [(3, b"TESTUID0000000000003"), (5, b"Xx9Yy8Zz"), (8, b"RM5764V2")])]))
    assert (c.uid, c.av_password) == ("TESTUID0000000000003", "Xx9Yy8Zz")


def test_v5_model_names_only_is_no_credentials():
    with pytest.raises(provision.NoCredentials) as err:
        provision.cameras(make_qr_cameras([(0, [(8, b"RM5766V2")]), (1, [(8, b"RM5766V2")])]))
    assert [(s.position, s.label, s.reason) for s in err.value.skipped] == [
        (1, "RM5766V2", "no_credentials"), (2, "RM5766V2", "no_credentials")]
    assert err.value.total == 2


def test_v5_some_cameras_without_credentials():
    d = provision.decode(make_qr_cameras([V5_CAMERAS[0], (1, [(2, b"VTECH_5766_cccc"), (8, b"RM5766V2")])]))
    assert [c.uid for c in d.cameras] == ["TESTUID0000000000001"]
    assert [(s.position, s.label, s.reason) for s in d.skipped] == [(2, "RM5766V2", "no_credentials")]
    assert d.key == "VT"


def test_v5_repeated_type_is_not_merged():
    """Two cameras under one index: neither is provisioned with the other's fields."""
    spliced = (0, [(2, b"VTECH_5754_bbbb"), (3, b"TESTUID0000000000002"), (4, b"Pl4inPwd")])
    d = provision.decode(make_qr_cameras([V5_CAMERAS[0], spliced, (1, V5_CAMERAS[1][1])]))
    assert [c.uid for c in d.cameras] == ["TESTUID0000000000002"]
    assert [(s.position, s.reason) for s in d.skipped] == [(1, "repeated_records")]
    with pytest.raises(InvalidQr, match="repeat"):
        provision.cameras(make_qr_cameras([V5_CAMERAS[0], spliced]))


def encrypt_qr(header, pt, key, iv):
    pt += b"\x00" * (-len(pt) % 16)
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return base64.b64encode(header + enc.update(pt) + enc.finalize()).decode()


def test_lf_key():
    pt = b"".join(bytes([0, t, len(v)]) + v for t, v in FIELDS)
    d = provision.decode(encrypt_qr(bytes([5]) + struct.pack(">H", len(pt)), pt,
                                    provision.QR_AES_KEY_LF, provision.QR_AES_IV))
    assert (d.key, d.cameras[0].uid) == ("LF", "TESTUID0000000000001")
    v1 = b"1,VTECH_5764_abcd,TESTUID0000000000001,Tok3nAB1"
    d = provision.decode(encrypt_qr(bytes([1, len(v1)]), v1, provision.QR_AES_KEY_LF, provision.QR_AES_IV))
    assert (d.key, d.cameras[0].av_password) == ("LF", "Tok3nAB1")


CSV_RECORD = b"VTECH_5766_dddd,TESTUID0000000000004,Cr3dXyzW,0011223344556677,001122334455"


@pytest.mark.parametrize("version, key, iv, label", [
    (3, provision.QR_V3_KEY, provision.QR_V3_IV, "v3"),
    (2, provision.QR_AES_KEY, provision.QR_AES_IV, "VT"),
    (4, provision.QR_AES_KEY_LF, provision.QR_AES_IV, "LF"),
])
def test_untested_versions_are_recognised_not_provisioned(version, key, iv, label):
    pt = CSV_RECORD + b"|" + CSV_RECORD
    with pytest.raises(provision.UntestedFormat) as err:
        provision.cameras(encrypt_qr(bytes([version]) + struct.pack(">H", len(pt)), pt, key, iv))
    assert (err.value.version, err.value.key, err.value.records) == (version, label, 2)


def test_untested_version_that_does_not_decrypt():
    with pytest.raises(provision.UntestedFormat) as err:
        provision.cameras(base64.b64encode(bytes([3, 0, 16]) + bytes(range(16))).decode())
    assert (err.value.version, err.value.key) == (3, None)


def test_v5_both_password_types_is_enhanced():
    c = provision.provision(make_qr([(3, b"TESTUID0000000000001"), (4, b"Pl4inPwd"), (5, b"Pw0rdXyz")]))
    assert (c.av_password, c.plain) == ("Pw0rdXyz", False)


def test_parity_with_kit_several_cameras():
    kit = _kit("vtech_provision")
    with_model = [(0, [(3, b"TESTUID0000000000003"), (5, b"Xx9Yy8Zz"), (8, b"RM5764V2")])]
    for qr in (make_qr_cameras(V5_CAMERAS), make_v1_qr(V1_CAMERAS), make_qr_cameras(with_model)):
        ours, theirs = provision.cameras(qr), kit.provision_all_from_qr(qr)
        assert [(c.uid, c.av_password, c.authkey, c.plain) for c in ours] == \
            [(c.uid, c.av_password, c.authkey, c.plain) for c in theirs]


def test_v1_shaped_but_implausible_is_invalid():
    bogus = base64.b64encode(bytes([0x01, 0x10]) + b"\x00" * 16).decode()
    with pytest.raises(InvalidQr):
        provision.provision(bogus)


def test_missing_password_rejected():
    with pytest.raises(provision.NoCredentials, match="UID"):
        provision.provision(make_qr([(3, b"TESTUID0000000000001")]))


@pytest.mark.parametrize("pwd", ["Pw0rdXyz", "a", "x" * 32])
def test_parity_with_kit(pwd):
    kit = _kit("vtech_provision")
    qr = make_qr([(3, b"TESTUID0000000000001"), (5, pwd.encode())])
    ours, theirs = provision.provision(qr), kit.provision_from_qr(qr)
    assert (ours.uid, ours.av_password, ours.authkey, ours.account) == \
        (theirs.uid, theirs.av_password, theirs.authkey, theirs.account)
    assert (provision.QR_AES_KEY, provision.QR_AES_IV, provision.HKDF_MASTER_KEY, provision.FACTORY_AV_PASSWORD) == \
        (kit.QR_AES_KEY, kit.QR_AES_IV, kit.HKDF_MASTER_KEY, kit.FACTORY_AV_PASSWORD)
    assert (provision.QR_AES_KEY_LF, provision.QR_V3_KEY, provision.QR_V3_IV) == \
        (kit.QR_AES_KEY_LF, kit.QR_V3_KEY, kit.QR_V3_IV)



def test_v5_uid_without_password_is_no_credentials():
    with pytest.raises(provision.NoCredentials):
        provision.cameras(make_qr_cameras([(0, [(3, b"TESTUID0000000000003"), (8, b"\x01")])]))


def test_v5_record_cut_short_is_dropped():
    qr = make_qr_cameras([(0, [(3, b"TESTUID0000000000001"), (5, b"Pw0rdXyz")])])
    raw = bytearray(base64.b64decode(qr))
    # Re-encrypt with the password record's length claiming more bytes than are left.
    pt = b"\x00\x03\x14TESTUID0000000000001\x00\x05\x08Pw0rdXyz\x00\x07\x40\x00\x11"
    pt += b"\x00" * (-len(pt) % 16)
    enc = Cipher(algorithms.AES(provision.QR_AES_KEY), modes.CBC(provision.QR_AES_IV)).encryptor()
    qr = base64.b64encode(bytes(raw[:3]) + enc.update(pt) + enc.finalize()).decode()
    c = provision.provision(qr)
    assert (c.uid, c.mac) == ("TESTUID0000000000001", "")


@pytest.mark.parametrize("extra", [
    [(0, [(40, b"x")])],                      # a type over 32
    [(17, [(2, b"x")])],                      # an index over 16
])
def test_v5_records_past_a_bad_one_are_kept(extra):
    c, = provision.cameras(make_qr_cameras([(0, FIELDS), *extra]))
    assert c.uid == "TESTUID0000000000001"


def test_v5_type_zero_record_is_skipped():
    pt = b"\x00\x00\x02ab" + b"".join(bytes([0, t, len(v)]) + v for t, v in FIELDS)
    c, = provision.cameras(encrypt_qr(bytes([5]) + struct.pack(">H", len(pt)), pt,
                                      provision.QR_AES_KEY, provision.QR_AES_IV))
    assert c.uid == "TESTUID0000000000001"


def test_v5_nonzero_padding_is_kept_when_records_carry_credentials():
    pt = b"".join(bytes([0, t, len(v)]) + v for t, v in FIELDS) + b"\x01"
    c, = provision.cameras(encrypt_qr(b"\x05\x00\x40", pt, provision.QR_AES_KEY, provision.QR_AES_IV))
    assert c.uid == "TESTUID0000000000001"


def test_declared_length_shorter_than_the_padding():
    pt = b"".join(bytes([0, t, len(v)]) + v for t, v in FIELDS) + b"\x01\x02\x03"
    c, = provision.cameras(encrypt_qr(bytes([5]) + struct.pack(">H", len(pt) - 3), pt,
                                      provision.QR_AES_KEY, provision.QR_AES_IV))
    assert c.uid == "TESTUID0000000000001"
