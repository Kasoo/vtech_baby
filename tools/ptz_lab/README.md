# ptz_lab: working out how a camera pans and tilts

A toolkit for a coding agent (or a person) to run pan/tilt experiments on a VTech camera they own, with
the owner present, and to measure how far each move shifts the picture. The camera never reports where
it is pointing, so the toolkit measures movement from the live view: it decodes the video, keeps small
greyscale frames and works out the shift between frames by phase correlation.

`ptz_lab.py` sends exactly the steps it is given, logs when each was sent, and with `--record` measures
the result. Deciding what to try next is up to you: this file gives the background, the open questions
and a starting plan.

## Safety: read first

The camera is a live baby monitor.

- **Only with the owner present and agreeing.** Moving the camera changes what the monitor shows. Any
  step list that moves the camera is refused unless you pass `--allow-movement`. Pass it only once the
  owner has said they are there and the camera may move.
- **Put the camera back.** Take a `snapshot` before you start and use `compare` at the end. Nudge it
  back with short `run:` moves until `compare` reports close to zero, or ask the owner to re-aim it.
- **A `run:` move keeps going until a stop arrives**, with no timer on the camera. `ptz_lab.py` always
  sends a stop after a step list that moved the camera, including after an error, Ctrl-C or SIGTERM.
  Don't `kill -9` it mid-move. If it does die mid-move, send a stop with `ptz_lab.py run stop
  --allow-movement`.
- **Change nothing else.** No night-light, lullaby, talk-back or setting changes. The toolkit has no
  commands for them.
- **The parent handset can be digitally zoomed.** While it is, a move pans the zoomed crop and the motor
  doesn't turn. Ask the owner to un-zoom it first. The toolkit can't read the zoom state.

## Setup

You need a host on the camera's own network segment (LAN discovery is a broadcast), a checkout of this
repo, and the camera's credentials.

**Inside the Home Assistant container** (the simplest option: everything is already installed). Put the
checkout somewhere the container can see, such as the config directory, then:

```sh
docker exec -it homeassistant bash        # or podman
cd /config/vtech_baby                    # wherever the checkout is
python3 tools/ptz_lab/ptz_lab.py --ha-config /config info
```

`--ha-config` reads the credentials from the integration's config entry. If there are several cameras,
add `--camera "<entry title>"`.

**On an ordinary Linux machine** on the same network:

```sh
python3 -m venv .venv
.venv/bin/pip install "vtech-link==<the version in custom_components/vtech_baby/manifest.json>" av numpy cryptography
.venv/bin/python tools/ptz_lab/ptz_lab.py info
```

Here the credentials come from the environment: `VTECH_UID`, `VTECH_PWD`, and `VTECH_AUTHKEY` for an
enhanced camera, or `VTECH_PLAIN=1` for a plain one. `VTECH_ACCOUNT` defaults to `admin`.
`docs/vtech-lan-kit/client/vtech_provision.py --qr '<pairing QR text>' --env` prints these from the
pairing QR. You can also point `--ha-config` at a copy of the HA config directory.

Treat the credentials as secrets: don't paste them into logs, issues or commits. `ptz_lab.py` prints no
credentials.

**Sessions.** Home Assistant keeps its own session to the camera, and a second one usually works. If
connecting fails with a capacity or `max_sessions` error, ask the owner to disable the camera's entry in
Home Assistant while you experiment, and to re-enable it afterwards. If the camera isn't found, pass its
IPv4 address with `--peer`.

## Commands

All commands take `--ha-config DIR`, `--camera NAME` and `--peer IP` before the command name.

| Command | Moves the camera? | What it does |
|---|---|---|
| `info` | no | Connects and prints the device info: model, firmware, `pan_tilt` (whether the camera reports that it pans and tilts: true, false, or null when the firmware doesn't say) and the raw capability bytes. |
| `run STEPS [options]` | if the steps do | Sends the steps; `--record` also measures the movement. |
| `analyze DIR` | no | Measures the movement again from a run's saved frames. |
| `snapshot FILE.png` | no | Saves the current picture (160 px wide, greyscale) as a reference. |
| `compare FILE.png` | no | How far the picture is now from a reference: `dx_px`, `dy_px` and fractions of the picture. Reliable while the two pictures overlap by about half or more. |

`run` options: `--allow-movement`, `--repeat N` (default 1), `--idle S` (seconds between repeats, default
4), `--record`, `--lead S` (recorded before the first step, default 1), `--tail S` (recorded after the
last step, default 3), `--out DIR`. `STEPS` can be `@file` to read them from a file.

### Steps

A `;`- or newline-separated list. `#` starts a comment.

| Step | Sends |
|---|---|
| `run:left` / `right` / `up` / `down` | `0x1001` control `3` / `6` / `1` / `2`: a move that runs until a stop. The integration's buttons use these. |
| `hold:left` / `right` / `up` / `down` | `0x1001` control `0x3c` / `0x3d` / `0x3e` / `0x3f`: a move that the camera also ends by itself (see below). |
| `stop` | `0x1001` control `0`. |
| `ctl:<control>[,<speed>]` | Any control byte, with an optional speed byte (default 4, or 0 for a stop). For example `ctl:0x3c,8`. |
| `wait:<seconds>` | A pause, 0–30 s. |
| `mark:<label>` | A label in the log only. |

After the last step `run` sends one more stop if any step moved the camera. To see a move end by itself,
put a long enough `wait:` before the end.

## What `run --record --out DIR` writes

| File | Contents |
|---|---|
| `events.jsonl` | One JSON object per event: `t` (monotonic seconds, the same clock as the frames), `rel` (seconds since the start), `event` (`device`, `recording`, `repeat`, `send`, `mark`), and for `send` the `control`, `speed`, `step` and repeat number `n`. |
| `motion.csv` | Per decoded frame: `t`, `rel`, the shift from the previous frame `dx`, `dy` (pixels at 160 px wide), the running total `x`, `y`, and the running total as a fraction of the picture `x_frac`, `y_frac`. |
| `summary.json` | Per repeat: `onset_after_first_send`, `last_motion_after_first_send`, `last_motion_after_last_stop` (seconds) and `moved_x_frac`, `moved_y_frac`, or `"moved": false`. |
| `frames.npz` | The frames (`t`, `frames`), for `analyze` or your own analysis. |
| `first.png`, `last.png` | The first and last frames. |
| `steps.txt` | The steps as given. |

How to read them:

- **Sign.** `dx` is how the picture's content moved: positive means it moved right. When the camera pans
  left, the content moves right. Check the sign with one `run:` move before relying on it.
- **Latency.** A frame's time is when it arrived, not when it was captured. Every onset includes the
  video delay, so compare onsets between experiments rather than reading them as absolute. The baseline
  `run:` experiment gives you the delay.
- **A frame counts as moving** when it shifted more than 0.5 px from the previous one.
- **The measurement works best on a lit, textured scene that is otherwise still.** It is unreliable in
  night vision on a plain wall, with something moving in the picture, or with motion blur from a very
  fast move. Look at `first.png` and `last.png`, and if `motion.csv` is noisy while the camera is still,
  say so in your results.

## What is known, and what isn't

The protocol reference is `docs/vtech-lan-kit/docs/30-opcode-reference.md`, section "Pan / tilt". In short:

- `0x1001` is never acknowledged and nothing is pushed back. The speed byte has had no effect so far.
- `1`/`2`/`3`/`6` run until a stop. On one RM5764V2, 0.5 s of `3` shifted the picture by about a fifth
  of its width, consistently.
- `0x3c`–`0x3f`:
  - The camera stops these by itself 1.5 s after the last one it accepted.
  - While the camera thinks the motor is moving, another one only restarts that countdown.
  - The camera clears its "moving" state when the motor reports that it has finished, not when it sends
    a stop. So one sent soon after a previous move may do nothing.
  - The camera passes a stop to the motor whatever started the move.
  - The parent handset uses these: one on key down and on each key repeat, then a stop on release.
- **One user found `hold:` + `stop` after 0.5 s unpredictable:** usually much further than `run:` for
  the same time, sometimes only a little.

Open questions:

1. How far does a `hold:` tap of 0.2 / 0.5 / 1.0 s go, and how much does it vary? Compare it with `run:`.
2. Does a stop end a `hold:` move part-way, or does the move run on to the 1.5 s countdown?
3. With no stop, how long does a `hold:` move run: 1.5 s, or something else?
4. Does a second `hold:` during a move extend it?
5. Does a `hold:` sent soon after a previous move ended do nothing, and how soon is too soon?
6. Does the speed byte change anything for either family (`ctl:3,1` against `ctl:3,8`, `ctl:0x3c,1`
   against `ctl:0x3c,8`)?
7. Does the motor stop by itself at the end of its travel? Is pan travel the same in both directions?
8. Does `info` report `pan_tilt: true`? If it says `null`, the integration falls back to the model name.

## A starting plan

Pair every move with the same move in the other direction, so the camera stays near where it started.
Leave at least 3 s after each stop, so the camera has finished its move before the next one. Use
`--record --out runs/<name>` throughout, and `--repeat 5` or more where variation matters.

```sh
L="python3 tools/ptz_lab/ptz_lab.py --ha-config /config"
$L info
$L snapshot runs/start.png

# 1. Baseline: run-until-stop, 0.5 s, there and back.
$L run 'run:left; wait:0.5; stop; wait:3; run:right; wait:0.5; stop; wait:3' \
   --allow-movement --record --repeat 5 --out runs/run-0.5

# 2. hold: taps of different lengths.
for t in 0.2 0.5 1.0; do
  $L run "hold:left; wait:$t; stop; wait:3; hold:right; wait:$t; stop; wait:3" \
     --allow-movement --record --repeat 5 --out runs/hold-$t
done

# 3. hold: with no stop (self-stop time). There and back.
$L run 'hold:left; wait:4; hold:right; wait:4' --allow-movement --record --repeat 3 --out runs/hold-nostop

# 4. A second hold: during the move.
$L run 'hold:left; wait:0.75; hold:left; wait:4; hold:right; wait:0.75; hold:right; wait:4' \
   --allow-movement --record --repeat 3 --out runs/hold-extend

# 5. A quick second press after a stop: 0.3 s against 3 s.
$L run 'hold:left; wait:0.3; stop; wait:0.3; hold:left; wait:0.3; stop; wait:3; hold:right; wait:0.3; stop; wait:3; hold:right; wait:0.3; stop; wait:3' \
   --allow-movement --record --repeat 3 --out runs/hold-quick

$L compare runs/start.png    # then nudge back with short run: moves until close to zero
```

Each `summary.json` answers most questions directly. For anything odd, plot or read `motion.csv` around
the `send` times in `events.jsonl`, for example to see whether motion stops within a frame or two of a
stop, or carries on to about 1.5 s after the move started.

## Reporting back

Post a short summary on the issue or pull request that asked for it:

- the `info` output (model, firmware, `pan_tilt`, the capability bytes)
- what you ran (the step lists)
- for each open question: what you saw, with the numbers from `summary.json` (median and range across repeats)
- anything that contradicts the kit

Leave out the camera's UID, passwords, network addresses and the frames themselves.
