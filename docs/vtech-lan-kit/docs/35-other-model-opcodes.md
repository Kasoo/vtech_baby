# 35 — Other-model opcodes (untested)

The opcodes in `30-opcode-reference.md` are characterised on the RM5754HD. The protocol carries a larger
opcode set for features that model does not have — motorised pan/tilt, on-camera digital zoom, a
multi-colour night light, a humidity sensor. This page lists those opcodes so a client for another model
(e.g. RM5764HD, RM5766HD, VM901C) has a starting point. Which features a camera has is in its `DEVINFO`
reply (`70-device-info.md`).

> **Except `0x1001`'s directional moves and stop (`30-opcode-reference.md`), the opcodes here are
> UNTESTED.** An opcode being defined for the family does **not** mean a given model implements it — the RM5754HD, for instance, ignores the "NEW"
> night-light opcodes below and honours only the classic `0x7a2` (a characterised RM5754HD result —
> `30-opcode-reference.md`). Payload layouts here are declared struct shapes, not verified wire
> captures. Treat every field as opaque until you confirm it on your own camera.
> **Verify with `../client/vtech_feature_probe.py`** (connect, then listen to what the camera emits and/or
> send one opcode and watch the reply) before relying on anything here, and open an issue with what you
> find so it can be promoted into `30-opcode-reference.md` with a real capture behind it.

Conventions as in `30-opcode-reference.md`: little-endian, `@N` byte offsets, `wordN` = Nth 32-bit LE
integer. Reply opcodes are listed explicitly in each row. The "AMB" opcodes carry the high bit set and
are written here as unsigned 32-bit hex.

## Motorised pan/tilt (RM5764, RM5766)

`0x1001` and the control values these cameras act on are in `30-opcode-reference.md` ("Pan / tilt");
which cameras pan and tilt is in `DEVINFO` (`70-device-info.md`). The rest of this section is the standard
ThroughTek PTZ set, which these cameras don't implement: no preset store or recall, no patrol. A separate
parking (rest-position) opcode pair, `0x7d8`/`0x7da`, is in `37-further-opcodes.md` (unconfirmed).

| Opcode | Name | Request payload | Reply | Semantics |
|---|---|---|---|---|
| `0x1001` | `IOTYPE_USER_IPCAM_PTZ_COMMAND` | 8B `SMsgAVIoctrlPtzCmd` `{byte control, byte speed, byte point, byte limit, byte aux, byte channel, byte reserved[2]}`; the cameras here read only `control` | — | Standard layout. |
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

These are the standard values. The cameras here act only on `0`–`3` and `6` of them, plus their own
`0x3c`–`0x3f` (`30-opcode-reference.md`).

## On-camera digital zoom / crop (suspected models: RM7766 and other higher-resolution-sensor models — not confirmed)

Models with a higher-resolution sensor than their stream crop and scale a window out of the sensor — a
digital pan/tilt/zoom, distinct from a motor. VTech exposes this as an "AMB" block:

| Opcode | Name | Request payload | Reply | Semantics |
|---|---|---|---|---|
| `0xFF001004` → `0xFF001005` | `IOTYPE_USER_SETAMBCROPSET_REQ` | 21B `{int x, int y, int width, int height, float32 zoomScale, byte channel}` | `0xFF001005` | Set the crop/zoom window into the sensor. `x,y,width,height` describe the window; `zoomScale` is the magnification. |
| `0xFF001002` → `0xFF001003` | `IOTYPE_USER_SETAMBZOOMSET_REQ` | 3B `{byte, byte, byte}` | `0xFF001003` | Zoom step. |
| `0xFF001000` → `0xFF001001` | `IOTYPE_USER_SETAMBPTEX_REQ` | 12B `{int32, int32, byte, byte}` | `0xFF001001` | Digital pan/tilt (extended). |
| `0x781` → `0x782` | `IOTYPE_USER_IPCAM_GET_LENS_CORRECTION_REQ` | 4B `0` | `0x782` | Lens de-warp state (likely paired with the crop above). SET = `0x783` → `0x784`. |

## Colour night-light (RM5766, RM5756, RM7756)

Cameras that answer `0x7c6`. `DEVINFO` has a flag for it (`70-device-info.md`, `@51` bit 1), but some models
set it without having the light. They don't implement the preset light (`0x7a0`/`0x7a2`); the RM5754HD
doesn't implement this family.

> **Unconfirmed:** none of this family has been exercised against a live camera yet.

| Opcode | Name | Request payload | Reply | Semantics |
|---|---|---|---|---|
| `0x7d4` | `IOTYPE_VTECH_RM_SERIES_SET_NIGHT_LIGHT_NEW_REQ` | 8B: byte`@0` = selector, bytes`@1..3` = R, G, B (read only for selector `0x20`), rest `0` | `0x7d5`: 4B, byte`@0` = `1` | Set the light. Selector: **`0` = off; `0x20` = this colour**; `1`–`7` = a preset colour; `0x10`, `0x11`, `0x12` = the three white modes (`0x7c4` modes `2`, `3`, `4`, in that order). The preset colours and what the white modes look like are not characterised. |
| `0x7c6` | get night-light | 4B `0` | `0x7c7`: 8B `{mode, R, G, B, 0, 0, 0, 0}` | Current state. `mode` `0` = off; `1` = the colour in R, G, B; after a white mode, `2`/`3`/`4` (unconfirmed). After a preset colour, not characterised. |
| `0x7c4` | `IOTYPE_VTECH_RM_SERIES_SET_NIGHT_LIGHT_REQ` | 4B `{mode, R, G, B}`: mode `0` = off, `1` = this colour, `2`/`3`/`4` = white modes | `0x7c5`: 4B, carrying the preset index matching the colour; layout not characterised | A second setter for the same light. |
| `0x7c8` | `..._SET_NIGHT_LIGHT_BRIGHTNESS_REQ` | byte`@0` = status (`0` = automatic, `1` = `level`), byte`@1` = level; total length not characterised | `0x7c9`: 4B, byte`@0` = `1` | Brightness. Level range not characterised (5 levels suspected). GET `0x7ca`. |
| `0x7cc` | `..._SET_NIGHT_LIGHT_TIMER_REQ` | `word1` = enabled, `word2` = minutes; `word0` and the total length not characterised | `0x7cd`: not characterised | Sleep timer. GET `0x7ce`. |
| `0x7d6` | get (new) | not characterised | — | A second state read for the `0x7d4` family. |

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
