#!/usr/bin/env python3
"""vtech_feature_probe.py — explore a camera's control opcodes and see how it reacts.

A diagnostics helper for trying features this kit has not characterised on your model — pan/tilt,
digital zoom, a multi-colour light, and anything else in `../docs/35-other-model-opcodes.md`. It does
two things:

  LISTEN (default, read-only, safe)   open a session and print every IOCtrl the camera emits — replies
                                      and asynchronous pushes — decoded where the opcode is known and
                                      dumped as hex / int32 words / ascii where it is not. Useful for
                                      seeing what your camera announces, or what a reply looks like.

  SEND (--send OPCODE)                send one opcode (by name or raw number) with a payload you choose,
                                      then listen briefly and print whatever comes back.

Opcodes may be named (PTZ_COMMAND, SETAMBZOOMSET, NIGHT_LIGHT_NEW, GET_PARAMS, …; run --list) or given
as a raw number (--send 0x1001, --send 0xFF001004, or a decimal). Run --list to see the catalogue.

> SAFETY — this is a live baby monitor. LISTEN changes nothing and is safe to run unattended. SEND can
> move the camera and make it emit light and sound, and the opcodes here are UNTESTED, so a wrong value
> may put the camera in an unexpected state. --send therefore requires you to confirm someone is at the
> camera (prompt, or --yes-at-camera). Note the current value before you change a setting and set it
> back when you are done; a pan/tilt nudge is cancelled by sending PTZ_COMMAND control=STOP.

Inputs are the same as vtech_probe.py (which should pass first — this tool assumes a working session):
  VTECH_LIBDIR   patched SDK .so set + companion (../docs/00-prerequisites.md)
  VTECH_UID VTECH_PWD VTECH_AUTHKEY VTECH_ACCOUNT (default admin), or --uid/--pwd/--authkey/--account,
  or --qr TEXT to derive them; VTECH_PLAIN=1 / --plain for a plain-mode camera.

Run it on a host sharing the camera's L2 LAN segment.
"""
from __future__ import annotations

import argparse
import ctypes as C
import os
import struct
import sys
import time

import vtech_camera_client as vc
import vtech_provision as vp


# ── Opcode catalogue ─────────────────────────────────────────────────────────
# Untested other-model opcodes (names → code), mirroring ../docs/35-other-model-opcodes.md. The known,
# characterised opcodes come from the reference client's registry (vc.Op.REGISTRY) and are merged in
# below, so --list and name resolution cover both sets.
OTHER_MODEL = {
    "PTZ_COMMAND":    (0x1001, "pan/tilt: 8B {control,speed,point,limit,aux,channel,0,0}; control via --ptz"),
    "PRESET_SET":     (0x440,  "store current position in a preset slot (reply 0x441)"),
    "PRESET_GET":     (0x442,  "list presets (reply 0x443)"),
    "CRUISE_START":   (0x600,  "auto-pan patrol start; payload mode 1=horizontal 0=vertical"),
    "CRUISE_STOP":    (0x601,  "auto-pan patrol stop"),
    "SETAMBCROPSET":  (0xFF001004, "digital crop/zoom window: 21B {x,y,w,h,float zoom,ch} (reply 0xFF001005)"),
    "SETAMBZOOMSET":  (0xFF001002, "digital zoom step: 3B (reply 0xFF001003)"),
    "SETAMBPTEX":     (0xFF001000, "digital pan/tilt: 12B (reply 0xFF001001)"),
    "GET_LENS_CORRECTION": (0x781, "lens de-warp state (reply 0x782; SET 0x783)"),
    "NIGHT_LIGHT_NEW":     (0x7d4, "colour light: 8B {selector,R,G,B,0..}: 0 off, 0x20 = R,G,B; use --rgb"),
    "NIGHT_LIGHT_BRIGHTNESS": (0x7c8, "colour-light brightness: byte@0 status (0 auto, 1 level), byte@1 level"),
    "NIGHT_LIGHT_TIMER":   (0x7cc, "colour-light sleep timer: word1 enabled, word2 minutes"),
    "NIGHT_LIGHT_GET":     (0x7c6, "read colour-light state: reply 0x7c7 {mode,R,G,B,0..}"),
    "GET_ENVIRONMENT":     (0x362, "ISP environment/anti-flicker mode byte (NOT humidity; reply 0x363)"),
    "GET_EXTENDED_PARAMS": (0x7ba, "extended params incl. humidity @38, temp tenths @36/@37 (reply 0x7bb)"),
    "GET_BRIGHTNESS": (0x602, "image brightness (reply 0x603; SET 0x604)"),
    "GET_CONTRAST":   (0x606, "image contrast (reply 0x607; SET 0x608)"),
    "GET_VIDEOMODE":  (0x372, "flip/mirror: 0 normal 1 flip 2 mirror 3 both (reply 0x373; SET 0x370)"),
}

# PTZ control codes for --ptz (SMsgAVIoctrlPtzCmd.control).
PTZ_CONTROL = {
    "stop": 0, "up": 1, "down": 2, "left": 3, "left_up": 4, "left_down": 5, "right": 6,
    "right_up": 7, "right_down": 8, "auto": 9, "set_point": 10, "clear_point": 11,
    "goto_point": 12, "flip": 19,
    # Self-stopping moves: the camera stops ~1.5 s after the last one (unconfirmed live).
    "hold_left": 0x3C, "hold_right": 0x3D, "hold_up": 0x3E, "hold_down": 0x3F,
}

# Names for labelling incoming opcodes that have no entry in the reference client's registry.
PUSH_NAMES = {
    0x1fff: "EVENT_REPORT (push: motion/sound/temp)", 0x785: "DAYNIGHT_STATE (push)",
    0x738: "TEMP_NOTIFY (push)", 0x74f: "PARENT_ACTIVE (push)", 0x7ac: "PARAMS_CHANGE (push)",
}


def _u32(code: int) -> int:
    """Normalise a possibly-signed opcode (e.g. the SDK's -16773116) to unsigned 32-bit."""
    return code & 0xFFFFFFFF


def catalogue() -> dict[str, int]:
    """name -> code, merging the known registry and the untested other-model set."""
    names = {op.name: op.code for op in vc.Op.REGISTRY.values()}
    names.update({k: v[0] for k, v in OTHER_MODEL.items()})
    return names


def name_for(code: int) -> str:
    code = _u32(code)
    op = vc.Op.REGISTRY.get(code)
    if op is not None:
        return op.name
    for k, v in OTHER_MODEL.items():
        if _u32(v[0]) == code:
            return k
    return PUSH_NAMES.get(code, "unknown")


def resolve(token: str) -> int:
    """A name (case-insensitive) or a number (0x.., decimal, or signed) -> an unsigned opcode."""
    t = token.strip()
    try:
        return _u32(int(t, 0))
    except ValueError:
        pass
    for name, code in catalogue().items():
        if name.lower() == t.lower():
            return _u32(code)
    raise SystemExit(f"unknown opcode '{token}'. Run --list to see names, or give a number like 0x1001.")


# ── Decoding ─────────────────────────────────────────────────────────────────
def describe(code: int, raw: bytes) -> str:
    """A best-effort decode of a reply/push body: the registry decoder if known, else a generic dump."""
    op = vc.Op.REGISTRY.get(_u32(code))
    if op is not None and op.dec is not None:
        try:
            return f"decoded {op.dec(raw)}"
        except Exception as e:                       # an untested model may not match the known layout
            return f"(known decoder failed: {e}) " + _generic(raw)
    return _generic(raw)


def _generic(raw: bytes) -> str:
    words = [struct.unpack_from("<i", raw, i)[0] for i in range(0, len(raw) - 3, 4)]
    ascii_ = "".join(chr(b) if 32 <= b < 127 else "." for b in raw)
    return f"hex={raw.hex()} words={words} ascii='{ascii_}'"


# ── Payload builders ─────────────────────────────────────────────────────────
def ptz_payload(direction: str, speed: int, point: int) -> bytes:
    control = PTZ_CONTROL[direction]
    # SMsgAVIoctrlPtzCmd wire order: control, speed, point, limit, aux, channel, reserved[2].
    return bytes([control & 0xFF, speed & 0xFF, point & 0xFF, 0, 0, 0, 0, 0])


def rgb_payload(spec: str) -> bytes:
    parts = [int(x, 0) & 0xFF for x in spec.split(",")]
    if len(parts) != 3:
        raise SystemExit("--rgb wants R,G,B (e.g. --rgb 255,0,0)")
    return bytes([0x20, parts[0], parts[1], parts[2], 0, 0, 0, 0])


def payload_for(a, code: int) -> bytes:
    if a.ptz is not None:
        return ptz_payload(a.ptz, a.speed, a.point)
    if a.rgb is not None:
        return rgb_payload(a.rgb)
    if a.payload is not None:
        try:
            return bytes.fromhex(a.payload.replace(" ", ""))
        except ValueError:
            raise SystemExit(f"--payload must be hex bytes, got '{a.payload}'")
    op = vc.Op.REGISTRY.get(code)
    if op is not None:                               # a known opcode: use its own encoder with defaults
        return op.enc()
    print("  (no --payload given for an unknown opcode; sending 4 zero bytes, the common GET shape)")
    return b"\0\0\0\0"


# ── Session ──────────────────────────────────────────────────────────────────
def open_session(a) -> tuple[vc.TUTK, int]:
    """Connect + authenticate + send the DEVINFO prep, returning (TUTK, av channel)."""
    t = vc.TUTK(a.libdir)
    av = vc.open_av_session(t, a.uid.encode(), a.pwd.encode(), (a.authkey or "").encode(),
                            a.account.encode(), a.channel, plain=a.plain)
    vc.SND_DATA_DELAY.send(t, av)                    # conventional first IOCtrl (SDK may refuse; harmless)
    vc.DEVINFO.send(t, av)                           # required before the VTech GETs will answer
    return t, av


def drain(t: vc.TUTK, av: int, seconds: float, quiet_stop: bool = False) -> int:
    """Print every IOCtrl that arrives within `seconds`. Returns the count seen."""
    seen = 0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        typ = C.c_uint32(0)
        buf = C.create_string_buffer(1024)
        g = t.recv_ioctrl(av, C.byref(typ), C.cast(buf, C.c_void_p), 1024, 300)
        if g > 0:
            seen += 1
            code = typ.value
            print(f"  <- 0x{code:x} {name_for(code)} len={g}: {describe(code, buf.raw[:g])}")
        elif quiet_stop and seen:
            break
    return seen


def do_listen(a):
    t, av = open_session(a)
    print(f"\nlistening for {a.seconds}s — pushes and any pending replies (read-only, nothing sent):")
    n = drain(t, av, a.seconds)
    print(f"\n{n} IOCtrl(s) seen. Tip: trigger the camera (motion, a parent-handset change) while this "
          "runs to see what it emits.")


def do_send(a):
    code = resolve(a.send)
    payload = payload_for(a, code)
    print(f"\nabout to SEND 0x{code:x} {name_for(code)}  payload={payload.hex() or '(empty)'} "
          f"len={len(payload)}")
    if not confirm_active(a):
        print("aborted — no confirmation that someone is at the camera.")
        return
    t, av = open_session(a)
    rc = vc._send(t, av, code, payload)
    print(f"avSendIOCtrl -> {rc} ({'queued' if rc >= 0 else 'error'})")
    print(f"listening {a.seconds}s for a reply / reaction:")
    n = drain(t, av, a.seconds, quiet_stop=True)
    if n == 0:
        print("  (no IOCtrl came back — the camera may not implement this opcode, or it replies on an "
              "opcode/one-way push this run didn't catch. Watch the camera itself for a physical change.)")


def confirm_active(a) -> bool:
    print("  ! SEND can move the camera and make light/sound, and this opcode is UNTESTED on your model.")
    if a.yes_at_camera:
        return True
    try:
        return input("  Is someone at the camera and ready? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


# ── CLI ──────────────────────────────────────────────────────────────────────
def resolve_credentials(a):
    """Fill a.uid/pwd/authkey/account/plain from --qr or validate the directly-supplied set."""
    if a.qr:
        info = vp.inspect_qr(a.qr)
        if not info["provisionable"]:
            raise SystemExit(vp.format_inspection(info) + "\nThis QR cannot supply a credential set.")
        every = vp.provision_all_from_qr(a.qr)
        cams = [c for c in every if c.uid == a.uid] if a.uid else every
        if len(cams) != 1:
            raise SystemExit("QR holds several cameras; pick one with --uid: " + ", ".join(c.uid for c in every))
        c = cams[0]
        a.uid, a.pwd, a.authkey, a.account, a.plain = c.uid, c.av_password, c.authkey, c.account, c.plain
    required = ("uid", "pwd") if a.plain else ("uid", "pwd", "authkey")
    missing = [n for n in required if not getattr(a, n)]
    if missing:
        raise SystemExit("missing credentials: " + ", ".join(f"--{m}/VTECH_{m.upper()}" for m in missing)
                         + " (or --qr; --plain needs no authkey). Pass vtech_probe.py first to check them.")


def print_catalogue():
    print("Known opcodes (characterised on the RM5754HD):")
    for op in sorted(vc.Op.REGISTRY.values(), key=lambda o: o.code):
        print(f"  0x{op.code:<4x} {op.name:<42} {op.doc}")
    print("\nUntested other-model opcodes (../docs/35-other-model-opcodes.md):")
    for name, (code, note) in OTHER_MODEL.items():
        print(f"  0x{_u32(code):<8x} {name:<24} {note}")
    print("\nPTZ --ptz directions:", ", ".join(PTZ_CONTROL))


def main() -> int:
    ap = argparse.ArgumentParser(description="Explore a VTech camera's control opcodes (listen / send).")
    ap.add_argument("--list", action="store_true", help="print the opcode catalogue and exit")
    ap.add_argument("--send", metavar="OPCODE", help="send one opcode (name or number) then listen")
    ap.add_argument("--payload", help="request payload as hex bytes (e.g. 00000000); overrides builders")
    ap.add_argument("--ptz", choices=sorted(PTZ_CONTROL), help="build a PTZ_COMMAND payload for this direction")
    ap.add_argument("--speed", type=int, default=5, help="PTZ speed byte (with --ptz)")
    ap.add_argument("--point", type=int, default=0, help="PTZ preset index (with --ptz set/goto/clear)")
    ap.add_argument("--rgb", help="build a NIGHT_LIGHT_NEW custom-colour payload R,G,B (e.g. 255,0,0)")
    ap.add_argument("--seconds", type=float, default=6.0, help="how long to listen (default 6)")
    ap.add_argument("--yes-at-camera", action="store_true", help="skip the SEND safety prompt (you confirm someone is at the camera)")
    ap.add_argument("--channel", type=int, default=0, help="AV channel index")
    ap.add_argument("--uid", default=os.environ.get("VTECH_UID"))
    ap.add_argument("--pwd", default=os.environ.get("VTECH_PWD"))
    ap.add_argument("--authkey", default=os.environ.get("VTECH_AUTHKEY"))
    ap.add_argument("--account", default=os.environ.get("VTECH_ACCOUNT", "admin"))
    ap.add_argument("--plain", action="store_true",
                    default=os.environ.get("VTECH_PLAIN", "") not in ("", "0"),
                    help="plain-mode camera: connect with no authKey (or VTECH_PLAIN=1)")
    ap.add_argument("--qr", help="derive the credential set from a pairing QR")
    ap.add_argument("--libdir", default=os.environ.get("VTECH_LIBDIR"), help="SDK library directory (or VTECH_LIBDIR)")
    a = ap.parse_args()

    if a.list:
        print_catalogue()
        return 0
    if not a.libdir:
        ap.error("set VTECH_LIBDIR or pass --libdir (the patched SDK .so set; see ../docs/00-prerequisites.md)")
    resolve_credentials(a)

    if a.send or a.ptz or a.rgb:
        if not a.send:
            ap.error("--ptz/--rgb build a payload for --send; name the opcode too (e.g. --send PTZ_COMMAND --ptz left)")
        do_send(a)
    else:
        do_listen(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
