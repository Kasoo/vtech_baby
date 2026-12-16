# 37 — Further opcodes (named, not implemented)

These opcodes are known by number and name. **Every payload layout here is unconfirmed except those of
`0x7a8`, `0x7bc`, `0x7e0`, `0x769` and `0x312`**: elsewhere the fields are listed by name, in order, with
sizes and types not characterised. Capture a live exchange before relying on any of them, and
never send a write to a camera without its owner present. A name beginning `...` has the usual
`IOTYPE_VTECH_...` prefix, not confirmed. A number marked `~` is unconfirmed. Conventions as in
`30-opcode-reference.md`. Whether a given model implements a given opcode is unknown unless stated. In
the Reply column, "—" means the reply opcode is not known, not that there is no reply.

## Sensors / environment

| Request | Name | Reply | Payload | What it reports |
|---|---|---|---|---|
| `0x7e0` | `IOTYPE_VTECH_RM_SERIES_GET_HUMIDITY_REQ` | `0x7e1` | req 8B `0`; reply 12B: byte`@0`, byte`@1` = type (`0`, `0`), `u16@2` = `12` (the reply length), `@4` = humidity (layout of `@4..11` unconfirmed) | Relative humidity. Needs the session's `DEVINFO` prep. The RM5754HD, which has no humidity sensor, replies `00 00 0c 00` then zeros. |

## Detection

| Request | Name | Reply | Payload | What it reports |
|---|---|---|---|---|
| `0x7dc` | `..._SET_SOUND_SENSITIVITY_REQ` | — | `sensitivity` | Sets the sound-detect sensitivity. Not implemented on the RM5754HD. |
| `~0x7de` | `..._GET_SOUND_SENSITIVITY_REQ` | — | reply: `sensitivity` | Reads it. Not implemented on the RM5754HD (no reply). |
| `0x767` | `..._SET_MODE_SETTINGS_REQ` | — | `modeName`, `modeIndex`, `motionDetection`, `motionDetectSensitivity`, `motionDetectVR`, `soundDetection`, `soundDetectSensitivity`, `scheduleOn`, `weekday`, `beginHour`, `endHour`, `beginMin`, `endMin` | A named detection mode with a weekly schedule. |
| `0x769` | `..._GET_MODE_SETTINGS_REQ` | **`0x770`** (not request + 1) | req 4B `0`; reply below | Reads the mode settings. Needs the session's `DEVINFO` prep. |

**`0x770` reply** (772 bytes on the RM5754HD): `word0` = `0`, `word1` = number of modes (`3`), bytes
`@8..11` not characterised (`00 01 03 00` seen), then one 152-byte record per mode from `@12`:

| Record offset | Field |
|---|---|
| `+0` | mode name, NUL-terminated ASCII (`DisArmed`, `Armed`, `Schedule`) |
| `+120` | motion detection on (`1`) / off |
| `+121` | motion sensitivity (`50` seen) |
| `+122` | record on motion (`1` seen) |
| `+123`, `+124` | sound detection, sound sensitivity (unconfirmed: `0` in every mode seen) |
| `+144` | schedule on (`1`) / off |
| `+145` | weekdays, a bitmask (`0x3f` seen; the bit order is not characterised) |
| `+146`, `+147` | begin hour, begin minute |
| `+148`, `+149` | end hour, end minute |

Seen: `DisArmed` all zero; `Armed` motion on, 50, record, schedule 00:00–23:59; `Schedule` the same with
08:00–18:00. The rest of the reply after the last record is zero. `0x767` (SET) takes the same fields; its
layout and reply are unconfirmed.

Sound sensitivity has two paths. The separate `0x7dc` pair above exists, but the path in
use in this kit is the params block (`0x733` reply `@16`, set through `0x731`; `30-opcode-reference.md`).
Use that one.

## Network diagnostics (read-only)

| Request | Name | Reply | Payload (reply) | What it reports |
|---|---|---|---|---|
| `0x7a8` | `..._GET_CAM_WIFI_STATUS_REQ` | `0x7a9` | specified in `30-opcode-reference.md` ("Wi-Fi status") | Link quality, internet reachability, cloud-login state. |
| `0x7bc` | `..._GET_CAM_CONNECTED_ROUTER_INFO_REQ` | `0x7bd` | req 4B `0`; reply 36B: `@0` SSID (32 bytes, NUL-padded ASCII), byte`@32` mode, byte`@33` encryption type, byte`@34` signal (%, the same value as `0x7a9` `word0`), byte`@35` status (`1` seen). Mode and encryption values not characterised (`2`, `0x0a` seen) | The access point the camera is joined to. Answers without `DEVINFO` prep. |

## Firmware / OTA

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x705` | `..._GET_OTA_VERSION_REQ` | reply opcode not known | req: `enquiryNo`, `otaPath`; reply: `version`, `result` | Asks the camera for an available firmware version. |
| (number not known) | `..._UPGRADE_RESP` | — | `upgradeStatus.result` | Reply to a firmware-upgrade trigger. **State-changing.** |

## Provisioning writes (state-changing)

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x7e3` | `..._SET_WIFI_TUTK_KEY_REQ` | — | `ssid`, `password`, `mode`, `enctype`, `channel`; variant: `oldpasswd`, `newpasswd`, `pu_ssid` | Sets Wi-Fi credentials and the TUTK key over the session. Can strand the camera off the network; see `09-enhanced-activation.md` and `07-wifi-pairing.md` for the related flows. |
| `0x721` | `..._PUSH_DEVICENAME_REQ` | — | `devicename` | Sets the camera's display name. |
| `0x7b5` | `..._PUSH_USER_ACCOUNT_INFO_FROM_APPS_REQ` | — | `account` (32 bytes) | Hands the camera a user account string. |
| `0x7b7` (a notify; direction not characterised) | `..._PU_LCD_STATUS_NOTIFY` | — | `LCD status` | Parent-unit LCD state notification. |

## Event / recording database

On-camera recording store (SD-card models).

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x310` | `IOTYPE_USER_IPCAM_SETRECORD_REQ` | — | `recordType` | Sets the recording mode. |
| `0x312` | `IOTYPE_USER_IPCAM_GETRECORD_REQ` | `0x313` | req 8B `word0` = channel; reply 12B: `word0` = channel, `word1` = recording mode (`0` on the RM5754HD), `word2` = `0` | Reads it. Needs the session's `DEVINFO` prep. |
| `0x31a` | `IOTYPE_USER_IPCAM_RECORD_PLAYCONTROL` | — | `cmd`, `param`, `playBackCh`, datetime | Controls playback of a recording. |
| `0x33a` | `IOTYPE_USER_IPCAM_GET_PLAYBACK_REQ` | — | datetime | Requests playback from a time. |
| `0x761` | `..._SET_DELETEPLAYBACKEVENT` | — | datetime | Deletes one stored event. **Destructive.** |
| `0x779` | `..._SET_DELETE_ALLEVENT` | — | none | Deletes all stored events. **Destructive.** |
| `0x800` | `..._SET_EVENT_FAVOURITE_STATUS_BY_ID` | — | `id`, `isFavorite` | Marks an event as a favourite. |
| `0x802` | name not known (the pair of `0x800`) | — | `id`, `isRead` | Marks an event as read. |
| `0x80a` | `..._GET_THUMBNAIL_BY_ID_REQ` | — | `id` | Fetches an event's thumbnail. |
| (number not known) | `..._GET_EVENT_LIST_BY_TIME_REQ` | — | `eventType`, `isFavourite`, `isRead`, `start`, `end`, `maxNo`, flags | Lists events in a time range. The characterised listing is `0x788` (`30-opcode-reference.md`). |

## Names for opcodes specified elsewhere

Opcodes the kit already specifies, with the vendor name where it adds one. Payloads are not restated.

| Opcode | Vendor name | Where |
|---|---|---|
| `0x74b` / `0x74d` | `IOTYPE_VTECH_RM_SERIES_GET_TEMPERATURE_REQ` / `..._SET_TEMPERATURE_REQ` | `30-opcode-reference.md` (temperature) |
| `0x7a4` / `0x7a6` | `..._GET_MOTION_TRACKING_REQ` / `..._SET_MOTION_TRACKING_REQ`: the set payload is `sensitivity`, `videoRecording`, `setMotionTracking`; the get reply adds `motionTracking` (the kit lists `word0` sensitivity, `word1` video-record flag, `word2` = 0, so `word2` may be the tracking switch — unconfirmed) | `30-opcode-reference.md` (motion) |
| `0x7b0` / `0x7b2` | `..._GET_SOUND_SETTING_REQ`: the get reply is named `soundDetectAlert`, `cryDetectAlert` (two flags; the kit uses only `word0`) | `30-opcode-reference.md` (sound detection) |
| `0x731` / `0x733` | `..._SET_PARAMS` / `..._GET_PARAMS` | `30-opcode-reference.md` (params) |
| `0x735` | `..._STARTSTOP_LULLABY_REQ`: payload `playLullaby`, reply `lullaby`, `result` | `30-opcode-reference.md` (lullaby) |
| `0x790` / `0x792` | `IOTYPE_USER_IPCAM_SETNOTIFYFREQ` / `GETNOTIFYFREQ`: field `frequency` | `30-opcode-reference.md` (notification interval) |
| `0x324` / `0x326` | `IOTYPE_USER_IPCAM_SETMOTIONDETECT_REQ` / `IOTYPE_USER_IPCAM_GETMOTIONDETECT_REQ` (field `sensitivity`) | `30-opcode-reference.md` |
| `0x820` / `0x821` | `IOTYPE_VTECH_SET_CODE_REQ` / `_RESP` (live-view key exchange) | `50-media-decryption.md` |
| `0x1001` | `IOTYPE_USER_IPCAM_PTZ_COMMAND` | `30-opcode-reference.md`, `35-other-model-opcodes.md` |
| `0x709` / `0x711` | `IOTYPE_VTECH_GET_LED_REQ` / `IOTYPE_VTECH_SET_LED_REQ` (status LED) | `30-opcode-reference.md` |
| `0x713` / `0x715` | `IOTYPE_VTECH_GET_NIGHT_MODE_REQ` / `SET_NIGHT_MODE_REQ` (IR mode) | `30-opcode-reference.md` |
| `0x7c4`, `0x7c6`, `0x7ca`, `0x7ce`, `0x7d6` | `IOTYPE_VTECH_RM_SERIES_SET_NIGHT_LIGHT_REQ`, `..._GET_NIGHT_LIGHT_REQ`, `..._GET_NIGHT_LIGHT_BRIGHTNESS_REQ`, `..._GET_NIGHT_LIGHT_TIMER_REQ`, `..._GET_NIGHT_LIGHT_NEW_REQ` | `35-other-model-opcodes.md` (colour night-light) |
