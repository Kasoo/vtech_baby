# 35 — Other-model opcodes (untested)

The opcodes in `30-opcode-reference.md` are characterised on the RM5754HD. The protocol carries a larger
opcode set for features that model does not have — motorised pan/tilt, on-camera digital zoom, a
multi-colour night light, a humidity sensor. This page lists those opcodes so a client for another model
(e.g. RM5764HD, RM7766, VM901C) has a starting point. Each section names the models suspected to carry
that feature; the attributions are unconfirmed.

> **The other-model opcodes here are UNTESTED.** None of them has been confirmed against a camera that
> implements the feature. VTech ships one app across its whole range, so an opcode existing in the
> protocol does **not** mean a given model implements it — the RM5754HD, for instance, ignores the "NEW"
> night-light opcodes below and honours only the classic `0x7a2` (a characterised RM5754HD result —
> `30-opcode-reference.md`). Payload layouts here are declared struct shapes, not verified wire
> captures. Treat every field as opaque until you confirm it on your own camera.
> **Verify with `../client/vtech_feature_probe.py`** (connect, then listen to what the camera emits and/or
> send one opcode and watch the reply) before relying on anything here, and open an issue with what you
> find so it can be promoted into `30-opcode-reference.md` with a real capture behind it.

Conventions as in `30-opcode-reference.md`: little-endian, `@N` byte offsets, `wordN` = Nth 32-bit LE
integer. Reply opcodes are listed explicitly in each row. The "AMB" opcodes carry the high bit set and
are written here as unsigned 32-bit hex.

## Motorised pan/tilt/zoom (RM5764 family; VM901C suspected)

Directional moves with `0x1001` are confirmed on the RM5764V2 and characterised in
`30-opcode-reference.md` ("Pan / tilt"); the rest of this section is untested.

Standard ThroughTek PTZ. One command opcode carries a direction/action code plus a speed:

| Opcode | Name | Request payload | Reply | Semantics |
|---|---|---|---|---|
| `0x1001` | `IOTYPE_USER_IPCAM_PTZ_COMMAND` | 8B `SMsgAVIoctrlPtzCmd` `{byte control, byte speed, byte point, byte limit, byte aux, byte channel, byte reserved[2]}` | — | Drive the motor. `control` selects the action (table below); `speed` is the move rate; `point` indexes a preset for the point actions. Fire-and-forget. |
| `0x440` → `0x441` | `IOTYPE_PRESET_SETPRESET_REQ` | preset slot index (payload size not characterised) | `0x441` | Store the current position in a preset slot. |
| `0x442` → `0x443` | `IOTYPE_PRESET_GETPRESET_REQ` | 4B `0` | `0x443` | List stored presets. |
| `0x600` / `0x601` | `IOTYPE_CRUISEMODE_CRUISE_START` / `_STOP` | `mode` byte: `1` = horizontal, `0` = vertical (payload size not characterised) | — | Auto-pan patrol. |

`control` values (`SMsgAVIoctrlPtzCmd`):

```
0  STOP          5  LEFT_DOWN      10 SET_POINT      15 MODE_RUN       20 START
1  UP            6  RIGHT          11 CLEAR_POINT    16 MENU_OPEN
2  DOWN          7  RIGHT_UP       12 GOTO_POINT     17 MENU_EXIT
3  LEFT          8  RIGHT_DOWN     13 SET_MODE_START 18 MENU_ENTER
4  LEFT_UP       9  AUTO           14 SET_MODE_STOP  19 FLIP
```

A nudge is a directional `control` (e.g. `3` LEFT) with a `speed`, cancelled by a `STOP` (`0`). Presets
can be driven through this command (`SET_POINT` / `GOTO_POINT` with `point`) or the `0x440`/`0x442` pair.

## On-camera digital zoom / crop (suspected models: RM7766 and other higher-resolution-sensor models — not confirmed)

Models with a higher-resolution sensor than their stream crop and scale a window out of the sensor — a
digital pan/tilt/zoom, distinct from a motor. VTech exposes this as an "AMB" block:

| Opcode | Name | Request payload | Reply | Semantics |
|---|---|---|---|---|
| `0xFF001004` → `0xFF001005` | `IOTYPE_USER_SETAMBCROPSET_REQ` | 21B `{int x, int y, int width, int height, float32 zoomScale, byte channel}` | `0xFF001005` | Set the crop/zoom window into the sensor. `x,y,width,height` describe the window; `zoomScale` is the magnification. |
| `0xFF001002` → `0xFF001003` | `IOTYPE_USER_SETAMBZOOMSET_REQ` | 3B `{byte, byte, byte}` | `0xFF001003` | Zoom step. |
| `0xFF001000` → `0xFF001001` | `IOTYPE_USER_SETAMBPTEX_REQ` | 12B `{int32, int32, byte, byte}` | `0xFF001001` | Digital pan/tilt (extended). |
| `0x781` → `0x782` | `IOTYPE_USER_IPCAM_GET_LENS_CORRECTION_REQ` | 4B `0` | `0x782` | Lens de-warp state (likely paired with the crop above). SET = `0x783` → `0x784`. |

## Multi-colour night light ("NEW" night-light family; suspected model: RM7766 — not confirmed)

A richer night light than the RM5754HD's classic `0x7a2` (which takes a single preset byte 0–3). This
family adds on/off, custom RGB, fixed-colour and pattern modes, a brightness control and a timer. The
RM5754HD does **not** implement these.

| Opcode | Name | Request payload | Reply | Semantics |
|---|---|---|---|---|
| `0x7d4` | `..._SET_NIGHT_LIGHT_NEW_REQ` | 8B. On/off: `{state, 0,0,0,0,0,0,0}`. Custom colour: `{0x20, R, G, B, …}`. Fixed-colour / pattern variants also dispatch here with their own first byte. | — | Set the new night light (power / colour / pattern). |
| `0x7c8` | `..._SET_NIGHT_LIGHT_BRIGHTNESS_REQ_AUTO` / `_CUSTOM` | `{custom?1:0, level}` (field sizes / total length not characterised) | — | Brightness (auto vs a custom level). |
| `0x7cc` | `..._SET_NIGHT_LIGHT_TIMER_REQ` | `{enabled, minutes}` (field sizes / total length not characterised) | — | Night-light sleep timer. |
| `0x7d8` / `0x7da` | NEW night-light set-aux / get-state | not characterised | — | Write and read of the new night-light state. `0x7d9` / `0x7db` are the matching state-change notifies (pushes). |

Exact colour/pattern encodings beyond RGB (`0x20` prefix) are not characterised; confirm on a model
that implements this family.

## Humidity (suspected models: RM7766 and other sensor-equipped models — not confirmed) — no new opcode

Humidity is already in the extended-params reply, not a separate opcode: `0x7ba` → `0x7bb`, byte
`@38` = relative humidity (%), with `@36`/`@37` the °C/°F tenths digit (`30-opcode-reference.md`). On the
RM5754HD these three bytes are always `0` (no sensor). On a humidity-capable model, read `0x7ba` and check
`@38`.

**Not humidity:** `IOTYPE_USER_IPCAM_GET_ENVIRONMENT_REQ` `0x362` → `0x363` (SET `0x360` → `0x361`) carries
a single `mode` byte — an ISP environment / anti-flicker setting, unrelated to the humidity sensor.

## Other opcodes present in the protocol but uncharacterised here

Defined in the SDK and likely used by some models; payloads not described in this kit:
brightness (`IOTYPE_BRIGHT_*`, GET `0x602` / SET `0x604`), contrast (`IOTYPE_CONTRAST_*`, GET `0x606` /
SET `0x608`), video flip/mirror (`IOTYPE_USER_IPCAM_SET_VIDEOMODE_REQ` `0x370` → `0x371`, GET `0x372` →
`0x373`; mode `0` normal, `1` flip, `2` mirror, `3` both), and the storage/record families (FTP, SMTP,
Dropbox, SD-card list/format, recording, playback).
