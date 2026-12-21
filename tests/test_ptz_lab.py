"""tools/ptz_lab: step parsing, sending over the fake link, the motion measurement and credentials."""
import importlib.util
import json
import os
import sys
import time

import numpy as np
import pytest

from fake_camera import clip, enable_live_view
from fake_link import FakeLinkModule

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("ptz_lab", os.path.join(ROOT, "tools", "ptz_lab", "ptz_lab.py"))
lab = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = lab                       # @dataclass looks its module up here
_spec.loader.exec_module(lab)


def test_parse_steps():
    steps = lab.parse_steps("run:left; wait:0.5; stop\nhold:up; # comment\nctl:0x3d,8; mark:two; ctl:0")
    assert [(s.kind, s.control, s.speed) for s in steps if s.kind == "ctl"] == [
        ("ctl", 3, 4), ("ctl", 0, 0), ("ctl", 0x3E, 4), ("ctl", 0x3D, 8), ("ctl", 0, 0)]
    assert [s.seconds for s in steps if s.kind == "wait"] == [0.5]
    assert [s.label for s in steps if s.kind == "mark"] == ["two"]
    assert not lab.moves(lab.parse_steps("wait:1; mark:x"))


@pytest.mark.parametrize("bad", ["run:sideways", "spin:left", "wait:99", "ctl:300"])
def test_parse_steps_rejects(bad):
    with pytest.raises(ValueError):
        lab.parse_steps(bad)


def test_run_refuses_movement_without_the_flag(capsys):
    assert lab.main(["run", "run:left; wait:0.1; stop"]) == 2
    assert "--allow-movement" in capsys.readouterr().err


def test_run_steps_sends_each_control_then_a_final_stop(tmp_path):
    from vtech_lan import LinkSession
    mod = FakeLinkModule()
    s = LinkSession(mod, "UID", "k3yAuth8", "pw", keepalive_s=0, request_timeout_s=1)
    s.connect()
    log = lab.Log(tmp_path / "events.jsonl")
    lab.run_steps(s, lab.parse_steps("hold:left; wait:0.01; stop; wait:0.01"), log, repeat=2, idle=0.01)
    log.close()
    s.close()
    assert mod.camera.moves == [(0x3C, 4), (0, 0), (0x3C, 4), (0, 0), (0, 0)]
    sends = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    assert [e.get("n") for e in sends if e["event"] == "send"] == [0, 0, 1, 1, None]


def test_run_steps_stops_when_interrupted():
    from vtech_lan import LinkSession
    mod = FakeLinkModule()
    s = LinkSession(mod, "UID", "k3yAuth8", "pw", keepalive_s=0, request_timeout_s=1)
    s.connect()

    def log(event, **_fields):
        if event == "mark":
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        lab.run_steps(s, lab.parse_steps("run:left; mark:x"), log)
    s.close()
    assert mod.camera.moves == [(3, 4), (0, 0)]


def picture(seed=1, h=90, w=160):
    rng = np.random.default_rng(seed)
    big = rng.random((h // 6 + 4, w // 6 + 4))
    return np.kron(big, np.ones((6, 6)))       # blocky, so it has structure at every shift


def test_shift_measures_a_known_translation():
    base = picture()
    a, b = base[10:80, 10:150], base[13:83, 5:145]      # the view moved: content shifts right 5, up 3
    dx, dy = lab.shift(a, b)
    assert dx == pytest.approx(5, abs=0.5) and dy == pytest.approx(-3, abs=0.5)


def test_summarise_finds_motion_between_send_and_stop():
    base = picture(h=120, w=240)
    frames, times = [], []
    for i in range(30):
        off = min(max(i - 10, 0), 10) * 2                 # moves 2 px a frame between frames 10 and 20
        frames.append(base[10:100, 40 - off:200 - off])
        times.append(100 + i * 0.1)
    events = [{"t": 100.9, "event": "send", "control": "0x3", "n": 0},
              {"t": 102.0, "event": "send", "control": "0x0", "n": 0}]
    rows = lab.motion(times, frames)
    (res,) = lab.summarise(events, rows, 160, 90)
    assert res["onset_after_first_send"] == pytest.approx(0.2, abs=0.11)
    assert res["moved_x_frac"] == pytest.approx(20 / 160, abs=0.02)
    assert res["last_motion_after_last_stop"] == pytest.approx(0.0, abs=0.11)


def test_png_round_trip(tmp_path):
    img = (picture() * 255).astype(np.uint8)
    lab.write_png(tmp_path / "x.png", img)
    assert np.array_equal(lab.read_png(tmp_path / "x.png"), img)


def test_credentials_from_ha(tmp_path):
    entries = [{"domain": "vtech_baby", "title": "Nursery",
                "data": {"uid": "TESTUID0000000000001", "av_password": "pw", "authkey": "", "plain": True}},
               {"domain": "other", "title": "x", "data": {}}]
    (tmp_path / ".storage").mkdir()
    (tmp_path / ".storage" / "core.config_entries").write_text(json.dumps({"data": {"entries": entries}}))
    c = lab.from_ha(str(tmp_path), None)
    assert (c.uid, c.plain, c.account, c.name) == ("TESTUID0000000000001", True, "admin", "Nursery")
    with pytest.raises(SystemExit):
        lab.from_ha(str(tmp_path), "Lounge")


@pytest.mark.skipif(not clip(), reason="needs ffmpeg for the test clip")
def test_recorder_decodes_the_live_view():
    pytest.importorskip("av")
    from vtech_lan import LinkSession
    mod = FakeLinkModule()
    enable_live_view(mod.camera)
    s = LinkSession(mod, "UID", "k3yAuth8", "pw", keepalive_s=0, request_timeout_s=1)
    s.connect()
    rec = lab.Recorder(s)
    try:
        rec.start(warmup=5)
        end = time.monotonic() + 5
        while len(rec.frames) < 20 and time.monotonic() < end:
            time.sleep(0.02)
    finally:
        rec.stop()
        s.close()
    assert len(rec.frames) >= 20 and rec.error is None
    assert rec.frames[0].shape == (120, 160)                # 320x240 kept at 160 wide, greyscale
    assert rec.times == sorted(rec.times)
