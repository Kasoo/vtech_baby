#!/usr/bin/env python3
"""ptz_lab: run pan/tilt experiments on a VTech camera and measure how far the picture moves.

Instructions for running experiments: README.md next to this file. In short:

    ptz_lab.py info
    ptz_lab.py run 'run:left; wait:0.5; stop; wait:3' --allow-movement --record --out runs/baseline
    ptz_lab.py analyze runs/baseline
    ptz_lab.py snapshot ref.png          ptz_lab.py compare ref.png

Credentials come from Home Assistant's config entry (--ha-config) or from VTECH_* variables. Needs the
`vtech-link` package; --record, snapshot and compare also need `av` and `numpy`.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import struct
import sys
import threading
import time
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
# Appended, not prepended: the package has platform modules named like stdlib modules (select.py).
sys.path.append(str(ROOT / "custom_components" / "vtech_baby"))

from vtech_lan import LinkSession, VtechError, ops  # noqa: E402

PTZ = 0x1001
DIRECTIONS = ("up", "down", "left", "right")
FRAME_WIDTH = 160                 # frames are kept greyscale at this width
MOTION_PX = 0.5                   # a frame-to-frame shift above this many pixels counts as moving


# ── Steps ──────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Step:
    kind: str                     # "ctl" (send a 0x1001 control), "wait" or "mark"
    control: int = 0
    speed: int = 0
    seconds: float = 0.0
    label: str = ""


def parse_steps(text: str) -> list[Step]:
    """Parse a `;`-separated step list (README.md, "Steps")."""
    steps = []
    for raw in text.replace("\n", ";").split(";"):
        item = raw.strip()
        if not item or item.startswith("#"):
            continue
        name, _, arg = item.partition(":")
        name, arg = name.strip().lower(), arg.strip()
        if name in ("run", "hold"):
            if arg not in DIRECTIONS:
                raise ValueError(f"{item!r}: direction must be one of {', '.join(DIRECTIONS)}")
            table = ops.Move if name == "run" else ops.HoldMove
            control = int(table[arg.upper()])
            steps.append(Step("ctl", control, ops.MOVE_SPEED, label=item))
        elif name == "stop":
            steps.append(Step("ctl", 0, 0, label="stop"))
        elif name == "ctl":
            c, _, sp = arg.partition(",")
            control, speed = int(c, 0), int(sp, 0) if sp else (ops.MOVE_SPEED if int(c, 0) else 0)
            if not (0 <= control <= 255 and 0 <= speed <= 255):
                raise ValueError(f"{item!r}: control and speed are bytes")
            steps.append(Step("ctl", control, speed, label=item))
        elif name == "wait":
            seconds = float(arg)
            if not 0 <= seconds <= 30:
                raise ValueError(f"{item!r}: wait 0-30 s")
            steps.append(Step("wait", seconds=seconds))
        elif name == "mark":
            steps.append(Step("mark", label=arg))
        else:
            raise ValueError(f"{item!r}: unknown step (run, hold, stop, ctl, wait, mark)")
    return steps


def moves(steps: Sequence[Step]) -> bool:
    return any(s.kind == "ctl" for s in steps)


# ── Credentials and connecting ─────────────────────────────────────────────────
@dataclass
class Credentials:
    uid: str
    password: str
    authkey: str
    account: str
    plain: bool
    name: str


def from_ha(config_dir: str, camera: str | None) -> Credentials:
    """A vtech_baby config entry from Home Assistant's storage: the only one, or the one whose title or
    UID is `camera`."""
    path = Path(config_dir) / ".storage" / "core.config_entries"
    entries = [e for e in json.loads(path.read_text())["data"]["entries"] if e["domain"] == "vtech_baby"]
    if camera:
        entries = [e for e in entries if camera in (e.get("title"), e["data"].get("uid"))]
    if len(entries) != 1:
        titles = ", ".join(repr(e.get("title")) for e in entries) or "none"
        raise SystemExit(f"{path}: need exactly one vtech_baby entry (use --camera); found {titles}")
    e = entries[0]
    d = e["data"]
    return Credentials(d["uid"], d["av_password"], d.get("authkey") or "", d.get("account", "admin"),
                       bool(d.get("plain")), e.get("title") or "camera")


def from_env() -> Credentials:
    try:
        uid, password = os.environ["VTECH_UID"], os.environ["VTECH_PWD"]
    except KeyError as e:
        raise SystemExit(f"no credentials: give --ha-config, or set {e.args[0]} (README.md, \"Credentials\")")
    return Credentials(uid, password, os.environ.get("VTECH_AUTHKEY", ""),
                       os.environ.get("VTECH_ACCOUNT", "admin"), os.environ.get("VTECH_PLAIN") == "1", "camera")


def open_session(args: argparse.Namespace, module: Any = None) -> LinkSession:
    c = from_ha(args.ha_config, args.camera) if args.ha_config else from_env()
    if module is None:
        from vtech_lan import link
        module = link.load()
    s = LinkSession(module, c.uid, c.authkey, c.password, c.account, plain=c.plain or not c.authkey,
                    peer_hint=args.peer, name=c.name, keepalive_s=0)
    s.connect()
    return s


def describe(s: LinkSession) -> dict[str, Any]:
    """The device info, with the raw capability bytes (None: the reply is too short to carry them)."""
    d = s.devinfo

    def h(v: int | None) -> str | None:
        return None if v is None else hex(v)

    return {"model": d.model.strip(), "vendor": d.vendor.strip(), "firmware": d.firmware,
            "pan_tilt": d.pan_tilt, "functions@50": h(d.functions), "features@51": h(d.features),
            "features1@52": h(d.features1), "model_type@54": h(d.model_type)}


# ── Logging what was sent ──────────────────────────────────────────────────────
class Log:
    """Timestamped events (time.monotonic(), the clock live-view frames arrive on), printed and kept."""

    def __init__(self, path: Path | None):
        self.t0 = time.monotonic()
        self.events: list[dict[str, Any]] = []
        self._file = path.open("w") if path else None

    def __call__(self, event: str, **fields: Any) -> None:
        now = time.monotonic()
        rec = {"t": now, "rel": round(now - self.t0, 4), "event": event, **fields}
        self.events.append(rec)
        print(f"{rec['rel']:9.3f}  {event} {' '.join(f'{k}={v}' for k, v in fields.items())}", flush=True)
        if self._file:
            self._file.write(json.dumps(rec) + "\n")
            self._file.flush()

    def close(self) -> None:
        if self._file:
            self._file.close()


def send_control(s: LinkSession, control: int, speed: int) -> None:
    s._send_raw(PTZ, bytes([control, speed]) + bytes(6), "PTZ_COMMAND")  # noqa: SLF001


def run_steps(s: LinkSession, steps: Sequence[Step], log: Log, repeat: int = 1, idle: float = 4.0) -> None:
    """Run the steps `repeat` times with `idle` seconds between, then send a stop if anything moved."""
    sent = False
    try:
        for n in range(repeat):
            if n:
                time.sleep(idle)
            log("repeat", n=n)
            for st in steps:
                if st.kind == "ctl":
                    log("send", control=hex(st.control), speed=st.speed, step=st.label, n=n)
                    send_control(s, st.control, st.speed)
                    sent = True
                elif st.kind == "wait":
                    time.sleep(st.seconds)
                else:
                    log("mark", label=st.label, n=n)
    finally:
        if sent:
            send_control(s, 0, 0)
            log("send", control="0x0", speed=0, step="final stop")


# ── Live view: frames and how far the picture moved ────────────────────────────
class Recorder:
    """Decodes the live view on a thread and keeps small greyscale frames with their arrival times."""

    def __init__(self, session: LinkSession):
        import av
        self._av = av
        self._session = session
        self._source = session.media_source()
        self._codec = av.CodecContext.create("h264", "r")
        self.times: list[float] = []
        self.frames: list[Any] = []
        self.error: str | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)

    def start(self, warmup: float = 10.0) -> None:
        self._source.start()
        for op in (ops.AUDIO_START, ops.VIDEO_FULLRATE, ops.START):
            self._session.send(op)
        self._thread.start()
        end = time.monotonic() + warmup
        while not self.frames and time.monotonic() < end and not self.error:
            time.sleep(0.05)
        if not self.frames:
            raise SystemExit(f"live view: no decoded frame within {warmup:.0f} s ({self.error or 'no video'})")

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                for f in self._source.poll():
                    if not f.video or not f.data:
                        continue
                    for packet in self._codec.parse(f.data):
                        for frame in self._codec.decode(packet):
                            h = round(frame.height * FRAME_WIDTH / frame.width)
                            img = frame.reformat(width=FRAME_WIDTH, height=h, format="gray").to_ndarray()
                            self.times.append(f.arrived)
                            self.frames.append(img)
        except Exception as e:                          # noqa: BLE001 - reported by start()/stop()
            self.error = f"{type(e).__name__}: {e}"

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)
        for op in (ops.STOP, ops.AUDIO_STOP):
            try:
                self._session.send(op)
            except VtechError:
                pass
        self._source.close()

    def latest(self) -> Any:
        return self.frames[-1]


def shift(a: Any, b: Any) -> tuple[float, float]:
    """How far the picture moved from frame `a` to frame `b`, in pixels (+x: content moved right, +y: down),
    by phase correlation with a sub-pixel peak. Reliable while the two frames overlap by about half."""
    import numpy as np
    win = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    fa, fb = np.fft.fft2((a - a.mean()) * win), np.fft.fft2((b - b.mean()) * win)
    r = fb * np.conj(fa)
    corr = np.fft.ifft2(r / (np.abs(r) + 1e-9)).real
    py, px = np.unravel_index(np.argmax(corr), corr.shape)

    def sub(c_m: float, c_0: float, c_p: float) -> float:
        d = c_m - 2 * c_0 + c_p
        return 0.0 if d == 0 else 0.5 * (c_m - c_p) / d

    h, w = corr.shape
    dy = py + sub(corr[(py - 1) % h, px], corr[py, px], corr[(py + 1) % h, px])
    dx = px + sub(corr[py, (px - 1) % w], corr[py, px], corr[py, (px + 1) % w])
    return (dx - w if dx > w / 2 else dx), (dy - h if dy > h / 2 else dy)


def motion(times: Sequence[float], frames: Sequence[Any]) -> list[dict[str, float]]:
    """Frame-to-frame shift and the running total, as pixels and as fractions of the picture size."""
    import numpy as np
    rows, cx, cy = [], 0.0, 0.0
    for i in range(1, len(frames)):
        a, b = frames[i - 1].astype(np.float64), frames[i].astype(np.float64)
        dx, dy = shift(a, b)
        cx, cy = cx + dx, cy + dy
        rows.append({"t": times[i], "dx": dx, "dy": dy, "x": cx, "y": cy,
                     "x_frac": cx / a.shape[1], "y_frac": cy / a.shape[0]})
    return rows


def summarise(events: Sequence[dict[str, Any]], rows: Sequence[dict[str, float]],
              width: int, height: int) -> list[dict[str, Any]]:
    """Per repeat: when the picture started and stopped moving, relative to the first command sent and to
    the last stop sent, and how far it moved (fraction of the picture)."""
    repeats: dict[int, list[dict[str, Any]]] = {}
    for e in events:
        if e["event"] == "send" and "n" in e:
            repeats.setdefault(e["n"], []).append(e)
    starts = sorted((sends[0]["t"], n) for n, sends in repeats.items())
    out = []
    for i, (t_first, n) in enumerate(starts):
        t_end = starts[i + 1][0] if i + 1 < len(starts) else float("inf")
        window = [r for r in rows if t_first - 0.5 <= r["t"] < t_end]
        moving = [r for r in window if abs(r["dx"]) > MOTION_PX or abs(r["dy"]) > MOTION_PX]
        stops = [e["t"] for e in repeats[n] if e["control"] == "0x0"]
        res: dict[str, Any] = {"n": n, "frames": len(window)}
        if moving:
            res.update(
                onset_after_first_send=round(moving[0]["t"] - t_first, 3),
                last_motion_after_first_send=round(moving[-1]["t"] - t_first, 3),
                moved_x_frac=round(sum(r["dx"] for r in window) / width, 3),
                moved_y_frac=round(sum(r["dy"] for r in window) / height, 3))
            if stops:
                res["last_motion_after_last_stop"] = round(moving[-1]["t"] - stops[-1], 3)
        else:
            res["moved"] = False
        out.append(res)
    return out


def write_png(path: Path, img: Any) -> None:
    """An 8-bit greyscale PNG, without an imaging library."""
    h, w = img.shape
    raw = b"".join(b"\x00" + bytes(img[y].astype("uint8").tobytes()) for y in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def read_png(path: Path) -> Any:
    """Read back a PNG written by write_png."""
    import numpy as np
    data = path.read_bytes()
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(data):
        (n,), kind = struct.unpack(">I", data[pos:pos + 4]), data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
            if body[8:10] != b"\x08\x00":
                raise SystemExit(f"{path}: not an 8-bit greyscale PNG from this tool")
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw = np.frombuffer(zlib.decompress(idat), dtype=np.uint8).reshape(h, w + 1)
    if raw[:, 0].any():
        raise SystemExit(f"{path}: not a PNG from this tool (filtered rows)")
    return raw[:, 1:].copy()


# ── Commands ───────────────────────────────────────────────────────────────────
def cmd_info(args: argparse.Namespace) -> int:
    s = open_session(args)
    try:
        print(json.dumps({"device": describe(s), "link": s.info()}, indent=2, default=str))
    finally:
        s.close()
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    text = Path(args.steps[1:]).read_text() if args.steps.startswith("@") else args.steps
    steps = parse_steps(text)
    if moves(steps) and not args.allow_movement:
        print("refusing: these steps move the camera; pass --allow-movement (README.md, \"Safety\")",
              file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
        (out / "steps.txt").write_text(text)
    s = open_session(args)
    log = Log(out / "events.jsonl" if out else None)
    rec = None
    try:
        log("device", **describe(s))
        if args.record:
            rec = Recorder(s)
            rec.start()
            log("recording", width=rec.latest().shape[1], height=rec.latest().shape[0])
            time.sleep(args.lead)
        run_steps(s, steps, log, args.repeat, args.idle)
        if rec:
            time.sleep(args.tail)
    finally:
        if rec:
            rec.stop()
        log.close()
        s.close()
    if rec:
        if rec.error:
            print(f"live view: {rec.error}", file=sys.stderr)
        analyse(out, log.events, rec.times, rec.frames)
    return 0


def analyse(out: Path | None, events: Sequence[dict[str, Any]], times: Sequence[float],
            frames: Sequence[Any]) -> None:
    import numpy as np
    rows = motion(times, frames)
    h, w = frames[0].shape
    summary = summarise(events, rows, w, h)
    if out:
        np.savez_compressed(out / "frames.npz", t=np.array(times), frames=np.stack(frames))
        with (out / "motion.csv").open("w") as f:
            f.write("t,rel,dx,dy,x,y,x_frac,y_frac\n")
            t0 = events[0]["t"] if events else 0.0
            for r in rows:
                f.write(f"{r['t']:.4f},{r['t'] - t0:.4f},{r['dx']:.2f},{r['dy']:.2f},{r['x']:.2f},{r['y']:.2f},"
                        f"{r['x_frac']:.4f},{r['y_frac']:.4f}\n")
        (out / "summary.json").write_text(json.dumps(summary, indent=2))
        write_png(out / "first.png", frames[0])
        write_png(out / "last.png", frames[-1])
    print(f"{len(frames)} frames; per repeat:")
    for r in summary:
        print("  " + json.dumps(r))


def cmd_analyze(args: argparse.Namespace) -> int:
    import numpy as np
    out = Path(args.dir)
    events = [json.loads(line) for line in (out / "events.jsonl").read_text().splitlines()]
    data = np.load(out / "frames.npz")
    analyse(out, events, list(data["t"]), list(data["frames"]))
    return 0


def grab(args: argparse.Namespace, settle: float = 1.0) -> Any:
    s = open_session(args)
    rec = Recorder(s)
    try:
        rec.start()
        time.sleep(settle)
        return rec.latest()
    finally:
        rec.stop()
        s.close()


def cmd_snapshot(args: argparse.Namespace) -> int:
    img = grab(args)
    write_png(Path(args.file), img)
    print(f"{args.file}: {img.shape[1]}x{img.shape[0]}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    import numpy as np
    ref = read_png(Path(args.file)).astype(np.float64)
    now = grab(args).astype(np.float64)
    if now.shape != ref.shape:
        raise SystemExit(f"frame size changed: {now.shape} vs {ref.shape} (resolution setting?)")
    dx, dy = shift(ref, now)
    print(json.dumps({"dx_px": round(dx, 2), "dy_px": round(dy, 2), "x_frac": round(dx / ref.shape[1], 4),
                      "y_frac": round(dy / ref.shape[0], 4)}))
    return 0


def interrupt(_signum: int, _frame: Any) -> None:
    """SIGTERM unwinds like Ctrl-C, so a run still sends its final stop."""
    raise KeyboardInterrupt


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ha-config", help="Home Assistant config dir to read credentials from (/config in the container)")
    ap.add_argument("--camera", help="the config entry's title or UID, if there are several")
    ap.add_argument("--peer", help="the camera's IPv4 address, if LAN discovery doesn't find it")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="connect and print the device info (no movement)").set_defaults(fn=cmd_info)
    r = sub.add_parser("run", help="send a step list; optionally record the live view and measure motion")
    r.add_argument("steps", help="steps separated by ';', or @file")
    r.add_argument("--allow-movement", action="store_true", help="required for any step that sends 0x1001")
    r.add_argument("--repeat", type=int, default=1)
    r.add_argument("--idle", type=float, default=4.0, help="seconds between repeats")
    r.add_argument("--record", action="store_true", help="decode the live view and measure the motion")
    r.add_argument("--lead", type=float, default=1.0, help="seconds recorded before the first step")
    r.add_argument("--tail", type=float, default=3.0, help="seconds recorded after the last step")
    r.add_argument("--out", help="directory for events.jsonl, motion.csv, summary.json, frames.npz, PNGs")
    r.set_defaults(fn=cmd_run)
    a = sub.add_parser("analyze", help="measure the motion again from a run's saved frames")
    a.add_argument("dir")
    a.set_defaults(fn=cmd_analyze)
    sn = sub.add_parser("snapshot", help="save the current picture as a reference PNG (no movement)")
    sn.add_argument("file")
    sn.set_defaults(fn=cmd_snapshot)
    c = sub.add_parser("compare", help="how far the picture is now from a reference PNG (no movement)")
    c.add_argument("file")
    c.set_defaults(fn=cmd_compare)
    args = ap.parse_args(argv)
    signal.signal(signal.SIGTERM, interrupt)
    try:
        return args.fn(args)
    except VtechError as e:
        print(f"camera: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
