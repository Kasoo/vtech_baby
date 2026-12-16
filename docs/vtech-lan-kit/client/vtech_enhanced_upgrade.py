#!/usr/bin/env python3
"""vtech_enhanced_upgrade.py — convert a plain VTech camera to enhanced mode (authKey + DTLS).

This is the tool-shape from `../docs/09-enhanced-activation.md` §6: a **read-only probe by default**,
with the state-changing activation gated behind explicit attestations and a confirmation. It runs the
documented flow end-to-end:

  PROBE (default, safe)    connect plain, confirm the camera is plain and that `K` works, read the
                           firmware version (`DEVINFO` `0x330`→`0x331`) and report whether the camera
                           is known to support enhanced, then print what --apply WOULD do. Changes
                           nothing on the camera.

  APPLY (--apply)          only once the §7/§8 gates are satisfied and confirmed: send the activation
                           IOCtrl `0x7ef` (20 zero bytes), await `0x7f0` within 5 s, then tear down and
                           VERIFY by reconnecting with the authKey and running the §4 decision ladder.

> SAFETY. Activation is **one-way over the wire**: there is no deactivate opcode. The only route back
> to plain is a **physical re-pair** of the camera (`../docs/07-wifi-pairing.md`). If a mismatch arises
> (the camera's derived authKey ≠ the caller's), or a physical parent handset cannot speak enhanced,
> that client is locked out with `-68` until the re-pair. Do not --apply unless you are at the camera
> and ready to re-pair. The probe is always safe to run.

GATES for --apply (per 09 §7/§8). The probe reports each; --apply refuses unless they are attested:
  * CAMERA supports enhanced: its DEVINFO byte @52 bit 0 is set (../docs/70-device-info.md). Only when the
    reply is too short to carry @52, the owner may attest it ran enhanced before
    (--owner-confirms-prior-enhanced). A clear bit always refuses.
  * PARENT handset: exactly one of --no-parent-handset / --handset-supported / --accept-parent-lockout.
    (--handset-supported = the handset's Menu > Help > Product Info & Support shows Parent Unit
    Version 4.2.1.2 or newer, and the handset is still paired. The handset version cannot be read over the
    wire; it is owner-attested.)
  * --yes-i-have-repair-ready only skips the typed confirmation prompt; it never bypasses the gates.

Inputs (same as `vtech_probe.py`; the camera is currently PLAIN, so you supply UID + AV password `K`
and the authKey is derived for the verify step):
  VTECH_LIBDIR   patched SDK .so set + companion (`../docs/00-prerequisites.md`)
  VTECH_UID VTECH_PWD   (VTECH_ACCOUNT default "admin"); or --uid/--pwd/--account
  or --qr TEXT   derive UID + AV password from a pairing QR. A version-1 QR, or a version-5 QR with a
                 type-4 credential, is a plain camera (what this tool upgrades); a version-5 QR with a
                 type-5 credential is already enhanced and the probe will report "already-enhanced".

Run on a host sharing the camera's L2 LAN segment. Run `vtech_probe.py` first to confirm credentials
and reachability; this tool assumes a working plain session.
"""

import argparse
import ctypes as C
import os
import struct
import sys
import time

import vtech_camera_client as vc
import vtech_provision as vp

# Oldest parent handset build known to keep working through the switch (09 §7).
MIN_PARENT_FW = "4.2.1.2"


def enhanced_flag(devinfo):
    """DEVINFO @52 bit 0 (70-device-info.md): True/False, or None when the reply is too short to carry it.
    `tail` is the reply from @36 on, as hex."""
    tail = bytes.fromhex((devinfo or {}).get("tail") or "")
    return bool(tail[16] & 0x01) if len(tail) > 16 else None

# IOTC return codes interpreted by the verify ladder (`../docs/09-enhanced-activation.md` §4).
RC_WRONG_AUTHKEY = -68   # IOTC_ER_DEVICE_REJECT_BY_WRONG_AUTH_KEY   -> locked out
RC_NO_KEY_AUTH   = -69   # IOTC_ER_DEVICE_NOT_USE_KEY_AUTHENTICATION -> still plain
RC_TIMEOUT       = -13   # IOTC_ER_TIMEOUT -> transient, not lockout

ACTIVATE_OP   = 0x7ef    # enhanced-mode activation (request: 20 zero bytes)
ACTIVATE_RESP = 0x7f0    # any arrival within 5 s = accepted (body is int32=1; ignore the value)


# ── credential masking (so output can be pasted into an issue — 09 §6.5) ──────
def mask(s):
    """Letters -> A/a, digits -> 9, so lengths/shape show but the value does not."""
    return "".join("A" if c.isupper() else "a" if c.islower() else "9" if c.isdigit() else c for c in s)


# ── low-level SDK helpers (init once; manage each sid so none leaks) ───────────
def _opt(t, lib, name, restype, *argtypes):
    try:
        return t._fn(lib, name, restype, *argtypes)
    except AttributeError:
        return None


def init_sdk(libdir):
    t = vc.TUTK(libdir)
    t.set_license(vc._read_license(libdir).encode())
    t.iotc_init(0)
    t.set_search_port(32762)                      # the camera's LAN-search port
    t.av_init(16)
    # teardown calls the reference TUTK class doesn't bind; resolve them if the SDK exports them.
    t._av_stop = _opt(t, t.AV, "avClientStop", None, C.c_int)
    t._sess_close = _opt(t, t.IO, "IOTC_Session_Close", C.c_int, C.c_int)
    if t._av_stop is None or t._sess_close is None:
        print("  WARNING: this SDK build lacks avClientStop and/or IOTC_Session_Close; sessions may "
              "not close cleanly and the pre-activation session may linger during verify "
              "(90-ha-runtime.md documents the close order).")
    return t


def connect_plain(t, uid, sid):
    """IOTC_Connect_ByUID (no authKey) on an allocated sid. Returns the connect rc (>=0 or negative)."""
    if t.connect_plain is None:
        raise RuntimeError("this SDK build has no IOTC_Connect_ByUID")
    return t.connect_plain(uid, sid)


def connect_authkey(t, uid, sid, authkey):
    """IOTC_Connect_ByUIDEx with an authKey on an allocated sid. Returns the connect rc."""
    inbuf = (C.c_ubyte * 200)()
    struct.pack_into("<I", inbuf, 0x00, 160)       # struct size
    struct.pack_into("<I", inbuf, 0x04, 0)         # auth type (password)
    inbuf[0x08:0x08 + len(authkey)] = authkey      # authKey (enhanced security)
    struct.pack_into("<I", inbuf, 0x94, 15)        # connect timeout (s)
    struct.pack_into("<I", inbuf, 0x98, 0)         # NEWENUM tail
    return t.connect(uid, sid, C.cast(inbuf, C.c_void_p))


def av_start(t, ses, pwd, account, sec):
    """avClientStartEx. sec=0 plain AV login, sec=1 DTLS. Returns the AV channel (>=0) or rc."""
    ai = vc.AvIn(size=C.sizeof(vc.AvIn), sid=ses, ch=0, tmo=30,
                 acct=account, pwd=pwd, resend=1, sec=sec, auth=0)
    ao = vc.AvOut(size=C.sizeof(vc.AvOut))
    return t.av_start(C.byref(ai), C.byref(ao))


def close_session(t, av, sid):
    """Always close the sid (IOTC_Get_SessionID allocates a slot even when the connect fails)."""
    if av is not None and av >= 0 and t._av_stop:
        t._av_stop(av)
    if sid is not None and sid >= 0 and t._sess_close:
        t._sess_close(sid)


def await_opcode(t, av, want, deadline_s=5.0, bufsz=512):
    """Poll avRecvIOCtrl until `want` arrives or the deadline passes. Returns (bytes|None, last_rc)."""
    end = time.monotonic() + deadline_s
    last = None
    while time.monotonic() < end:
        typ = C.c_uint32(0)
        b = C.create_string_buffer(bufsz)
        g = t.recv_ioctrl(av, C.byref(typ), C.cast(b, C.c_void_p), bufsz, 500)
        last = g
        if g > 0 and typ.value == want:
            return b.raw[:g], g
    return None, last


def _devinfo_req():
    b = bytearray(20)
    b[0], b[1] = 0, 1                              # 4-byte header {0,1,...}; zero tail accepted
    return bytes(b)


# ── phases ────────────────────────────────────────────────────────────────────
def probe(t, uid, pwd, account):
    """Read-only: confirm plain + K, read firmware. Returns a facts dict; changes nothing."""
    out = {}
    sid = t.get_sid()
    av = None
    ses = connect_plain(t, uid, sid)
    out["keyless_connect"] = ses
    try:
        if ses == RC_WRONG_AUTHKEY:
            out["state"] = "already-enhanced"      # -68 to a keyless connect
            return out
        if ses < 0:
            out["state"] = "unreachable"
            return out
        av = av_start(t, ses, pwd, account, sec=0)
        out["av_plain"] = av
        if av >= 0:
            vc._send(t, av, vc.SND_DATA_DELAY.code, b"\0" * 4)   # conventional first IOCtrl
            vc._send(t, av, vc.DEVINFO.code, _devinfo_req())
            r = vc._recv_until(t, av, 0x331, tries=16, timeout_ms=500)
            out["devinfo"] = vc._dec_devinfo(r) if r else None
            out["state"] = "plain"
        else:
            out["state"] = "plain-connect-av-failed"
        return out
    finally:
        close_session(t, av, sid)


def apply_activation(t, uid, pwd, account, authkey):
    """Send 0x7ef, await 0x7f0, then tear down and verify with the authKey. Returns a result dict."""
    out = {}
    sid = t.get_sid()
    av = None
    ses = connect_plain(t, uid, sid)
    try:
        if ses < 0:
            return {"error": f"plain connect failed rc={ses} — cannot activate"}
        av = av_start(t, ses, pwd, account, sec=0)
        if av < 0:
            return {"error": f"plain avClientStartEx failed rc={av} — cannot activate"}
        vc._send(t, av, vc.SND_DATA_DELAY.code, b"\0" * 4)
        vc._send(t, av, vc.DEVINFO.code, _devinfo_req())
        vc._recv_until(t, av, 0x331, tries=8, timeout_ms=300)
        # activation: 20 zero bytes, await any 0x7f0 within a 5 s deadline (ignore the body value)
        vc._send(t, av, ACTIVATE_OP, b"\0" * 20)
        r, rc = await_opcode(t, av, ACTIVATE_RESP, deadline_s=5.0)
        out["activation_ack"] = (r is not None)
        out["activation_recv_rc"] = rc             # <0 = the session dropped (0x7ef restarts IOTC login)
    finally:
        close_session(t, av, sid)
    # the 0x7ef handler restarts the camera's IOTC login — let it come back before verifying
    time.sleep(3)
    out["verify"] = verify(t, uid, pwd, account, authkey)
    return out


def verify(t, uid, pwd, account, authkey):
    """§4 decision ladder: reconnect with the authKey and classify."""
    res = {}
    sid = t.get_sid()
    av = None
    ses = connect_authkey(t, uid, sid, authkey)
    res["authkey_connect"] = ses
    try:
        if ses >= 0:
            av = av_start(t, ses, pwd, account, sec=1)
            res["av_dtls"] = av
            res["verdict"] = "enhanced" if av >= 0 else "enhanced-iotc-but-av-failed"
            return res
        if ses == RC_WRONG_AUTHKEY:
            res["verdict"] = "LOCKED-OUT"          # camera activated, derived key != ours
            return res
        if ses == RC_NO_KEY_AUTH:
            res["verdict"] = "still-plain"         # safe: activation did not take
            return res
        if ses != RC_TIMEOUT:
            res["verdict"] = f"inconclusive-rc-{ses}"
            return res
    finally:
        close_session(t, av, sid)
    # -13 transient: wait for the camera to come back, re-probe keyless, then confirm (09 §4)
    time.sleep(3)
    return _verify_after_timeout(t, uid, pwd, account, authkey, res)


def _verify_after_timeout(t, uid, pwd, account, authkey, res):
    sid = t.get_sid()
    k = connect_plain(t, uid, sid)
    res["keyless_retry"] = k
    try:
        if k >= 0:
            res["verdict"] = "still-plain"
            return res
        if k != RC_WRONG_AUTHKEY:
            res["verdict"] = "unreachable-retry-later"
            return res
    finally:
        close_session(t, None, sid)
    # keyless now rejects (-68) -> camera is enhanced; confirm with the authKey
    sid2 = t.get_sid()
    r2 = connect_authkey(t, uid, sid2, authkey)
    res["authkey_retry"] = r2
    try:
        if r2 >= 0:
            res["verdict"] = "enhanced"
        elif r2 == RC_WRONG_AUTHKEY:
            res["verdict"] = "LOCKED-OUT"
        else:
            res["verdict"] = "unreachable-retry-later"   # a transient here is NOT lockout
        return res
    finally:
        close_session(t, None, sid2)


# ── reporting ───────────────────────────────────────────────────────────────
RECOVERY = """\
RECOVERY IF A CLIENT IS LOCKED OUT (verdict LOCKED-OUT, or a physical parent stops working):
  Enhanced mode cannot be turned off over the network. Return the camera to plain by RE-PAIRING it:
    1. Put the camera into pairing mode (the manufacturer's pair/factory-reset gesture).
    2. Re-provision it (../docs/07-wifi-pairing.md) — a pairing-mode SETPASSWORD clears enhanced.
  Have physical access to the camera before you run --apply."""


def camera_supported(facts, a):
    """09 §7 camera gate: DEVINFO @52 bit 0 set; owner attestation only when DEVINFO can't say."""
    flag = enhanced_flag(facts.get("devinfo"))
    return flag if flag is not None else bool(a.owner_confirms_prior_enhanced)


def parent_attestation(a):
    """09 §8 parent gate: exactly one owner attestation. Returns the chosen one, or None."""
    chosen = [n for n, v in (("no-parent-handset", a.no_parent_handset),
                             ("handset-supported", a.handset_supported),
                             ("accept-parent-lockout", a.accept_parent_lockout)) if v]
    return chosen[0] if len(chosen) == 1 else None


def report_probe(facts, a):
    print("\n== enhanced-upgrade probe (read-only) ==")
    st = facts.get("state")
    if st == "already-enhanced":
        print("  camera is ALREADY ENHANCED (keyless connect -> -68). Nothing to do.")
        return 0
    if st == "unreachable":
        print(f"  camera UNREACHABLE (keyless connect rc={facts['keyless_connect']}). "
              "Run vtech_probe.py; check you share the camera's LAN.")
        return 1
    if st != "plain":
        print(f"  could not confirm a plain session ({st}; av rc={facts.get('av_plain')}).")
        return 1

    di = facts.get("devinfo") or {}
    fw = di.get("fw")
    print(f"  camera is PLAIN and AV login with K succeeded (model={di.get('model')}, fw={fw}).")
    flag = enhanced_flag(di)
    if flag:
        print(f"  DEVINFO @52 bit 0 is set: firmware {fw} supports enhanced.")
    elif flag is False:
        print(f"  DEVINFO @52 bit 0 is clear: firmware {fw} has no enhanced mode. --apply will refuse.")
    else:
        print("  DEVINFO is too short to carry @52 — camera support is UNVERIFIED. Proceed only if the owner "
              "confirms the camera was enhanced before (e.g. its pairing QR carried a type-5 credential) — "
              "pass --owner-confirms-prior-enhanced.")
    print("\n  --apply WOULD: send 0x7ef, await 0x7f0 (5 s), then reconnect with the derived authKey "
          "and verify (09 §4). It refuses unless the camera gate above and a parent attestation are given.")
    print("\n  PARENT-UNIT WARNING: if a physical parent handset is in use, enabling enhanced can lock "
          f"it out unless its firmware includes the authKey path ({MIN_PARENT_FW} or newer — "
          "the owner reads 'Parent Unit Version' under the handset's Menu > Help > Product Info & "
          "Support) and it still holds this camera's AV password. The camera cannot report its parent's capability.")
    print(RECOVERY)
    return 0


def report_apply(res):
    print("\n== enhanced-upgrade APPLY ==")
    if "error" in res:
        print(f"  ABORTED: {res['error']}")
        return 1
    print(f"  activation 0x7f0 ack: {res.get('activation_ack')} (recv rc={res.get('activation_recv_rc')})")
    v = res.get("verify", {})
    verdict = v.get("verdict")
    print(f"  verify: {v}")
    print(f"\n  VERDICT: {verdict}")
    if verdict == "enhanced":
        print("  The camera is now enhanced (authKey + DTLS). Reconnect all clients with the authKey.")
        return 0
    if verdict == "LOCKED-OUT":
        print("  The camera accepted activation but its derived authKey does not match ours. "
              "Every client is locked out.")
        print(RECOVERY)
        return 2
    if verdict == "still-plain":
        print("  Activation did not take; the camera is still plain. No state change. Safe.")
        return 0
    print("  Inconclusive — do not assume a state. Re-probe once the camera is reachable; "
          "if a client is locked out, follow recovery.")
    print(RECOVERY)
    return 3


# ── CLI ───────────────────────────────────────────────────────────────────────
def resolve_credentials(a):
    if a.qr:
        every = vp.provision_all_from_qr(a.qr)
        cams = [c for c in every if c.uid == a.uid] if a.uid else every
        if len(cams) != 1:
            raise SystemExit("QR holds several cameras; pick one with --uid (masked): "
                             + ", ".join(mask(c.uid) for c in every))
        c = cams[0]
        a.uid, a.pwd, a.account = c.uid, c.av_password, c.account
    missing = [n for n in ("uid", "pwd") if not getattr(a, n)]
    if missing:
        raise SystemExit("missing: " + ", ".join(f"--{m}/VTECH_{m.upper()}" for m in missing)
                         + " (or --qr). The camera is plain, so only UID + AV password are needed.")


def confirm(a):
    """Typed confirmation (the last step). --yes-i-have-repair-ready skips only this prompt, not the gates."""
    if a.yes_i_have_repair_ready:
        return True
    print("\n!! --apply will send the one-way enhanced-activation opcode. If anything mismatches, a "
          "client (incl. a physical parent handset) can be locked out until you physically re-pair the "
          "camera.")
    try:
        return input("Type EXACTLY 'activate' to proceed: ").strip() == "activate"
    except EOFError:
        return False


def main():
    ap = argparse.ArgumentParser(description="Probe/activate enhanced mode on a VTech camera (09-enhanced-activation.md)")
    ap.add_argument("--apply", action="store_true", help="activate enhanced (default: read-only probe)")
    # camera-support gate (09 §7)
    ap.add_argument("--owner-confirms-prior-enhanced", action="store_true",
                    help="owner attests the camera ran enhanced before (only counts when DEVINFO can't say)")
    # parent-handset gate (09 §8) — exactly one required for --apply
    ap.add_argument("--no-parent-handset", action="store_true",
                    help="owner attests no physical parent handset is in use")
    ap.add_argument("--handset-supported", action="store_true",
                    help=f"handset's Menu > Help > Product Info & Support shows Parent Unit Version {MIN_PARENT_FW} or newer, and it is still paired")
    ap.add_argument("--accept-parent-lockout", action="store_true",
                    help="owner accepts a physical handset may be locked out until re-pair")
    ap.add_argument("--yes-i-have-repair-ready", action="store_true",
                    help="skip only the typed confirmation (you are at the camera, ready to re-pair); does NOT bypass the gates")
    ap.add_argument("--uid", default=os.environ.get("VTECH_UID"))
    ap.add_argument("--pwd", default=os.environ.get("VTECH_PWD"))
    ap.add_argument("--account", default=os.environ.get("VTECH_ACCOUNT", "admin"))
    ap.add_argument("--qr", help="derive UID + AV password from a pairing QR")
    ap.add_argument("--libdir", default=os.environ.get("VTECH_LIBDIR"), help="SDK library dir (or VTECH_LIBDIR)")
    ap.add_argument("--reveal-secrets", action="store_true",
                    help="print UID / AV password / authKey in clear (default: masked A/a/9 shapes)")
    a = ap.parse_args()
    if not a.libdir:
        ap.error("set VTECH_LIBDIR or pass --libdir (the patched SDK .so set; ../docs/00-prerequisites.md)")
    resolve_credentials(a)

    authkey = vp.derive_authkey(a.pwd)             # enhanced connect key derived from K (05-provisioning.md)
    uid = a.uid.encode()
    show = (lambda s: s) if a.reveal_secrets else mask
    tag = "" if a.reveal_secrets else "(masked)"
    print(f"UID{tag}={show(a.uid)}  account={a.account}  K{tag}={show(a.pwd)}  authKey{tag}={show(authkey)}")

    t = init_sdk(a.libdir)
    facts = probe(t, uid, a.pwd.encode(), a.account.encode())
    rc = report_probe(facts, a)

    if not a.apply:
        return rc

    # ── --apply gates (09 §7/§8): all must hold before anything is sent ──
    if facts.get("state") != "plain":
        print("\nGATE: not a confirmed plain camera — refusing to activate.")
        return rc
    if not camera_supported(facts, a):
        fw = (facts.get("devinfo") or {}).get("fw")
        print(f"\nGATE: camera support not established (fw={fw}, DEVINFO @52 bit 0 = "
              f"{enhanced_flag(facts.get('devinfo'))}). Refusing to activate.")
        return 1
    if parent_attestation(a) is None:
        print("\nGATE: give exactly one parent attestation — --no-parent-handset, --handset-supported, "
              "or --accept-parent-lockout. Refusing to activate.")
        return 1
    print(f"\ngates OK (camera supported; parent: {parent_attestation(a)}).")
    if not confirm(a):
        print("aborted — not confirmed.")
        return 0
    return report_apply(apply_activation(t, uid, a.pwd.encode(), a.account.encode(), authkey.encode()))


if __name__ == "__main__":
    sys.exit(main())
