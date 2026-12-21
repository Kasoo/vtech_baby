# 70 — Device information

`IOTYPE_USER_IPCAM_DEVINFO_REQ` (`0x330` → `0x331`) returns device identity and what the camera supports.
It doubles as the required prep before the VTech vendor GETs will reply and before the camera will stream
(see `20-ioctrl-framework.md`): send it once after the AV channel is up.

## Request

20 bytes. A 4-byte header `{0, 1, ...}` followed by 16 bytes. A zero-filled 16-byte tail is accepted.

## Response (`0x331`)

56 bytes. A reply shorter than 53 bytes carries no `@52`; every known firmware sends all 56.

| Offset | Size | Field | Notes |
|---|---|---|---|
| `@0` | 16 | model | NUL-terminated ASCII, e.g. `"RM5754"`. |
| `@16` | 16 | vendor | NUL-terminated ASCII, e.g. `"vtech"`. |
| `@32` | 4 | firmware version | Four version digits, little-endian order: `byte[35].byte[34].byte[33].byte[32]` — e.g. bytes `09 05 02 04` → **`4.2.5.9`**. |
| `@36` | 4 | channel | |
| `@40` | 4 | storage total, MB | |
| `@44` | 4 | storage free, MB | |
| `@48` | 1 | `0` | |
| `@49` | 1 | `1` | |
| `@50` | 1 | function flags | Bits below. |
| `@51` | 1 | feature flags | Bits below. |
| `@52` | 1 | feature flags 2 | Bits below. |
| `@53` | 1 | `0` | |
| `@54` | 2 | model type | u16. Values in the table below. |

The model, vendor, and firmware fields correspond to what a management UI would display as Model /
Firmware.

## Capability flags (`@50`..`@54`)

The flags are fixed in each firmware build: they say what the build supports, not what is switched on.

**`@52` feature flags 2**

| Bit | Meaning |
|---|---|
| 0 (`0x01`) | **The firmware supports enhanced security** (`0x7ef`, `09-enhanced-activation.md`). Clear: the camera has no enhanced mode. Firmware older than this byte sends `0`, which reads correctly as "no enhanced mode". |
| 3 (`0x08`) | **Floor stand fitted.** Unconfirmed; clear on every firmware recorded here. |
| 4 (`0x10`) | **A breathing-sensor accessory is paired.** Unconfirmed; clear on every firmware here. |
| 5 (`0x20`) | **The camera supports a breathing-sensor accessory.** Unconfirmed; clear on every firmware here. |
| 6 (`0x40`) | **Humidity alerting.** Unconfirmed; clear on every firmware here. |
| 7 (`0x80`) | Meaning not characterised. |

**`@53`** is `0` on every firmware recorded here. Bit 0 (`0x01`) marks a camera that answers the capability
query `0x852` (`37-further-opcodes.md`; unconfirmed).

**`@51` feature flags.** The camera does not mark which format it sends. Every firmware with the meanings
below has bits 4–7 of `@51` all set (`0xF0`); older firmware sends other values (`0x10`, `0x64`,
`0x6a`), in which the bits below mean nothing (`0x6a` has the colour-light and pan-tilt bits both set on a
camera with neither feature). So read the bits only when `@51 & 0xF0 == 0xF0`; otherwise take the features
from the model, using the "Values by model" table below.

| Bit | Meaning |
|---|---|
| 1 (`0x02`) | **Colour night-light** (the `0x7d4` family, `35-other-model-opcodes.md`). Not reliable on every model: see below. |
| 2 (`0x04`) | **Humidity sensor** (`35-other-model-opcodes.md`). Unconfirmed; clear on every current firmware recorded here. |
| 3 (`0x08`) | **Pan and tilt** (`0x1001`, `30-opcode-reference.md`). |
| 4 (`0x10`) | **Video/audio stream encryption** — the frame-level media encryption (`50-media-decryption.md`). This is a separate layer from enhanced security (`@52` bit 0, the IOTC/DTLS transport): a camera sets each independently of the other. Unconfirmed; set on every current firmware — it is part of the `0xF0` that marks the current format. |

The flags are what the firmware build claims, not what it finds fitted. A build shared by several models can
claim a feature one of them lacks: the RM5764V2 sets the colour night-light bit, and that model isn't known to
have a night-light. To find the light a camera supports, send both GETs (`0x7a0` and `0x7c6`) and see which is
answered; a camera ignores the one its firmware doesn't implement. An answer still shows only that the
firmware implements the light.

No flag marks the preset night-light (`0x7a2`); a camera has it if it answers `0x7a0`. A camera has at
most one of the two night-lights.

**`@50` function flags.** Unconfirmed meanings: bit 0 (`0x01`) motion tracking, bit 2 (`0x04`) sound
alert, bit 3 (`0x08`) cry alert, bit 6 (`0x40`) a pan-tilt parking position. Bit 0 of `@49` is
likewise unconfirmed as motion recording. The other bits are not characterised.

**Values by model**, from one current firmware build of each. `@50`, `@51` and `@54` are the same in
every current build of a model; `@52` changes between builds (enhanced support comes and goes with the
build). The RM5754's and the RM5764V2's are as read from a camera (`??` = not recorded); the others haven't
been read from a live camera yet. The RM5764V2 differs from the RM5764: it has the RM5766's feature flags
and model type.

| Model | Camera | Night-light | `@48..@55` |
|---|---|---|---|
| RM5754 | fixed | preset (`0x7a2`) | `00 01 b6 f0 81 00 c8 00` |
| RM5764 | pan and tilt | none | `00 01 a6 f8 81 00 c9 00` |
| RM5764V2 (firmware 2.1.1.7) | pan and tilt (confirmed) | none known (the flag is set) | `?? ?? 80 fa 81 ?? e7 ??` |
| RM5766 | pan and tilt | colour | `00 01 a6 fa 81 00 e7 00` |
| RM5756, RM7756 | fixed | colour | `00 01 a6 f2 81 00 ef 00` |

In these builds `@52` is `0x81`; a build without enhanced security sends `0x80` or `0x00` there.
