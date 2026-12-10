"""The Baby Plus cloud helper (tools/vtech_cloud_credentials_plus.py), offline: a fake transport stands in
for the server. Covers the flow, masking (no values leak), registration opt-in, and failure handling."""
import importlib.util
import json
import os

import pytest
from cryptography.hazmat.primitives import serialization

_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools", "vtech_cloud_credentials_plus.py")
_spec = importlib.util.spec_from_file_location("vtech_cloud_credentials_plus", _PATH)
plus = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(plus)


def _responses(**over):
    base = {
        "/api/v1/account/signin": (200, {"success": True, "verification_email_require": True}),
        "/api/v1/account/verify/account-signin": (200, {"success": True}),
        "/api/v1/oauth/token": (200, {"access_token": "BEARERxyz"}),
        "/api/v1/account/key/pass": (200, {"success": True, "message": "Public key saved"}),
        "/api/v1/account/device/": (200, {"devices": [
            {"uuid": "ABCDEF1234567890GHIJ", "account": "admin", "password_enc": "QkFTRTY0PT0="}],
            "request_guid": "r"}),
    }
    base.update(over)
    return base


def _fake(responses):
    calls = []

    def transport(method, url, headers, body):
        path = url.split("vtech.com")[1]
        calls.append(path)
        status, data = responses.get(path, (404, {"message": "not found"}))
        return status, json.dumps(data).encode()

    return transport, calls


def _run(responses, **kw):
    transport, calls = _fake(responses)
    client = plus.Client(plus.api_base("us"), "nid", "creds-helper", transport=transport)
    kw.setdefault("region", "us")
    kw.setdefault("notification_id", "nid")
    kw.setdefault("device_token", "")
    kw.setdefault("register", False)
    flow = plus.run_flow("e@x.com", "pw", lambda: "123456", client=client, **kw)
    return flow, calls


def test_mask_shapes():
    assert plus.mask_str("ABCdef12") == "AAAaaa99"
    assert plus.mask_str("admin") == "aaaaa"
    assert plus.mask_str("\x00\x01rawbytes") == "<10 bytes binary>"
    assert plus.masked({"a": "Xy9", "n": 42, "b": True, "z": None}) == {
        "a": "str[3]:Aa9", "n": "int[2d]", "b": "bool", "z": "null"}


def test_default_flow_does_not_register():
    flow, calls = _run(_responses())
    assert "/api/v1/account/key/pass" not in calls
    assert calls[-1] == "/api/v1/account/device/"
    assert flow["registered"] is False and flow["rsa_key"] is None


def test_masked_report_leaks_no_values():
    flow, _ = _run(_responses())
    report = plus.masked_report(flow)
    blob = json.dumps(report)
    # the field names survive (paths), but no raw value does
    assert "password_enc" in blob and "uuid" in blob
    for secret in ("QkFTRTY0", "ABCDEF1234567890GHIJ", "BEARERxyz"):
        assert secret not in blob
    assert report["public_key_registered"] is False
    assert report["device_list_response_masked"]["devices"][0]["uuid"] == "str[20]:AAAAAA9999999999AAAA"


def test_register_opt_in_and_valid_private_key():
    flow, calls = _run(_responses(), register=True)
    assert "/api/v1/account/key/pass" in calls
    pem = plus.secret_report(flow)["rsa_private_key_pkcs8_pem"]
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    assert key.key_size == 2048
    # the public key we would register matches the private key
    pub = plus.public_key_pem(flow["rsa_key"]).encode()
    derived = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    assert derived == pub


def test_secret_report_absent_without_register():
    flow, _ = _run(_responses())
    assert "rsa_private_key_pkcs8_pem" not in plus.secret_report(flow)


def test_success_false_is_a_failure():
    bad = _responses(**{"/api/v1/account/verify/account-signin":
                        (200, {"success": False, "error": "verification-code-invalid"})})
    with pytest.raises(plus.CloudError, match="verify"):
        _run(bad)


def test_wrong_code_400_without_success_key_is_a_failure():
    # the documented 400 body has no "success" key — the old check let it through to oauth/token
    bad = _responses(**{"/api/v1/account/verify/account-signin":
                        (400, {"error": "verification-code-invalid"})})
    with pytest.raises(plus.CloudError, match="verify"):
        _run(bad)


def test_signin_401_without_success_key_is_a_failure():
    bad = _responses(**{"/api/v1/account/signin": (401, {"error": "unauthorized"})})
    with pytest.raises(plus.CloudError, match="sign-in"):
        _run(bad)


def test_oauth_token_401_explains_request_signing():
    bad = _responses(**{"/api/v1/oauth/token":
                        (401, {"message": "Authentication failed due to signature not found."})})
    with pytest.raises(plus.CloudError, match="x-request-signature"):
        _run(bad)


def test_device_list_404_is_a_failure():
    bad = _responses(**{"/api/v1/account/device/": (404, {"message": "not found"})})
    with pytest.raises(plus.CloudError, match="device list failed"):
        _run(bad)


def test_uid_as_dict_key_is_masked():
    # an unknown record might key by UID; the "safe to share" report must not print it verbatim
    odd = _responses(**{"/api/v1/account/device/":
                        (200, {"devices": {"TESTUID0000000000001": {"account": "admin"}}})})
    flow, _ = _run(odd)
    blob = json.dumps(plus.masked_report(flow))
    assert "TESTUID0000000000001" not in blob
    assert "<key[20]:AAAAAAA9999999999999>" in blob
    # a real field name is still kept
    assert '"account"' in blob


def test_masked_keys_do_not_collide():
    m = plus.masked({"ABC1": 1, "ABC2": 2})           # both mask to the same shape
    assert len(m) == 2 and "<key[4]:AAA9>" in m and "<key[4]:AAA9>#2" in m


def test_register_requires_reveal_secrets(capsys):
    transport, calls = _fake(_responses())
    rc = plus.main(["--region", "us", "--email", "e@x.com", "--register"], transport=transport)
    assert rc == 2
    assert "reveal-secrets" in capsys.readouterr().err
    assert calls == []            # refused before any network call


def test_key_preserved_on_post_registration_failure():
    # device list fails AFTER registration; the private key must still be recoverable from `out`
    bad = _responses(**{"/api/v1/account/device/": (500, {"message": "server error"})})
    transport, _ = _fake(bad)
    client = plus.Client(plus.api_base("us"), "nid", "creds-helper", transport=transport)
    out: dict = {}
    with pytest.raises(plus.CloudError):
        plus.run_flow("e@x.com", "pw", lambda: "123456", region="us", notification_id="nid",
                      device_token="", register=True, out=out, client=client)
    assert out["registered"] is True and out["rsa_key"] is not None
    assert "rsa_private_key_pkcs8_pem" in plus.secret_report(out)


def test_unexpected_response_shape_is_still_reported():
    # the response isn't keyed "devices"; its whole shape must still appear, not be dropped
    odd = _responses(**{"/api/v1/account/device/": (200, {"data": {"items": ["ABCD"]}})})
    flow, _ = _run(odd)
    masked = plus.masked_report(flow)["device_list_response_masked"]
    assert masked == {"data": {"items": ["str[4]:AAAA"]}}


def test_region_required(monkeypatch, capsys):
    monkeypatch.delenv("VTECH_REGION", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    transport, _ = _fake(_responses())
    rc = plus.main(["--email", "e@x.com"], transport=transport)
    assert rc == 1
    assert "region" in capsys.readouterr().err.lower()


def test_notification_id_is_stable_16_hex():
    nid = plus.device_notification_id("You@Example.com", b"machine-secret")
    assert len(nid) == 16 and all(c in "0123456789abcdef" for c in nid)
    # stable for the same computer + email (case/space-insensitive), different for another email
    assert nid == plus.device_notification_id(" you@example.com ", b"machine-secret")
    assert nid != plus.device_notification_id("other@example.com", b"machine-secret")
    assert nid != plus.device_notification_id("You@Example.com", b"other-secret")


def test_random_token_shape(monkeypatch):
    monkeypatch.delenv("VTECH_DEVICE_TOKEN", raising=False)
    monkeypatch.delenv("VTECH_NOTIFICATION_ID", raising=False)
    monkeypatch.setenv("VTECH_PASSWORD", "pw")
    monkeypatch.setenv("VTECH_CODE", "123456")
    sent = {}
    base = _responses()

    def transport(method, url, headers, body):
        path = url.split("vtech.com")[1]
        if path == "/api/v1/account/signin":
            sent["token"] = json.loads(body)["token"]
            sent["nid"] = headers["x-mobile-notification-id"]
        status, data = base.get(path, (404, {}))
        return status, json.dumps(data).encode()

    assert plus.main(["--region", "us", "--email", "e@x.com"], transport=transport) == 0
    assert len(sent["token"]) == 6 and sent["token"].isalnum()
    assert len(sent["nid"]) == 16 and all(c in "0123456789abcdef" for c in sent["nid"])


def test_trace_masks_all_values(capsys):
    flow, _ = _run(_responses())  # warm
    transport, _ = _fake(_responses())
    client = plus.Client(plus.api_base("us"), "nid", "creds-helper", transport=transport,
                         trace=lambda m: print(m))
    plus.run_flow("e@x.com", "pw", lambda: "123456", region="us", notification_id="nid",
                  device_token="", register=False, client=client)
    out = capsys.readouterr().out
    assert "BEARERxyz" not in out and "QkFTRTY0" not in out and "123456" not in out
