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
| `0x804` (extended: `0x80c`) | `IOTYPE_VTECH_GET_EVENT_LIST_BY_TIME_REQ` (extended `..._EX_REQ`) | `0x806` (`0x80e`) | `eventType`, `isFavourite`, `isRead`, `start`, `end`, `maxNo`, flags | Lists events in a time range (the reply arrives as an indication, not request + 1). Another characterised listing is `0x788` (`30-opcode-reference.md`). |
| `0x807` | `IOTYPE_VTECH_DELETE_EVENT_BY_ID_REQ` | `0x808` | event ids | Deletes events by id. **Destructive.** |
| `0x81a` | `IOTYPE_VTECH_SET_EVENT_PLAYBACK_TIME_REQ` | `0x81b` | `time`, `index` | Seeks within a stored event. |
| `0x81c` | `IOTYPE_VTECH_PLAYBACK_CTRL_REQ` | — (playback streams as `0x81e`/`0x81f` indications) | `time`, `cmd` | Controls playback (play/pause/skip). |

## Pan / tilt parking

For pan-tilt cameras whose `DEVINFO` reports a parking position (`70-device-info.md`, `@50` bit 6;
unconfirmed). Pan/tilt
itself is `0x1001` (`30-opcode-reference.md`, `35-other-model-opcodes.md`).

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x7d8` | `IOTYPE_VTECH_RM_SERIES_SET_PARKING_REQ` | `0x7d9` | `parking` (on/off) | Turns parking on or off. **State-changing (may move the camera).** |
| `0x7da` | `IOTYPE_VTECH_RM_SERIES_GET_PARKING_REQ` | `0x7db` | req 4B `0`; reply layout not characterised | Reads the parking state. |

## Colour night vision preview

Some models have colour night vision as well as infrared black-and-white, using the night-light to light the
room. These opcodes appear to switch that light on for a short time as a preview (unconfirmed). They carry no
colour, and are separate from the night-light opcodes (`35-other-model-opcodes.md`).

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x856` | `IOTYPE_VTECH_SET_COLOR_NIGHT_MODE_PREVIEW_REQ` | `0x857` | `status`, `level` | Starts or stops the preview. **State-changing (may light the LED).** |
| `0x858` | `IOTYPE_VTECH_GET_COLOR_NIGHT_MODE_PREVIEW_REQ` | `0x859` | req 4B `0`; reply `status`, `level`, `timer` | Reads the preview state. |
| `0x860` | `IOTYPE_VTECH_COLOR_NIGHT_MODE_PREVIEW_NOTIFY` | — | `status`, `level`, `timer` | Camera-pushed preview state. |

## Humidity alerting

The humidity reading is `0x7e0` (above). These read/set the humidity-alert thresholds and push changes, on
humidity-capable models.

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x7f2` | `IOTYPE_VTECH_RM_SERIES_GET_HUMIDITY_SETTING_REQ` | `0x7f3` | req 4B `0`; reply `alertOn`, `maxHumidity`, `minHumidity` | Reads the humidity-alert setting. |
| `0x7f4` | `IOTYPE_VTECH_RM_SERIES_SET_HUMIDITY_SETTING_REQ` | `0x7f5` | `alertOn`, `maxHumidity`, `minHumidity` | Sets it. **State-changing.** |
| `0x7e2` | `IOTYPE_VTECH_RM_SERIES_HUMIDITY_NOTIFY` | — | humidity (layout not characterised) | Camera-pushed humidity change. |

## Sleep profile

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x7e5` | `IOTYPE_VTECH_RM_SERIES_SET_SLEEP_PROFILE_REQ` | `0x7e6` | `enabled`, `value` (further layout not characterised) | Sets a sleep profile. **State-changing.** |
| `0x7e7` | `IOTYPE_VTECH_RM_SERIES_GET_SLEEP_PROFILE_REQ` | `0x7e8` | req `index`; reply not characterised | Reads it. |

## Identity (read-only)

| Request | Name | Reply | Payload | What it reports |
|---|---|---|---|---|
| `0x7e9` | `IOTYPE_VTECH_RM_SERIES_GET_DEVICE_NAME_REQ` | `0x7ea` | req 4B `0`; reply `deviceName` | The camera's display name (set with `0x721`). |
| `0x7eb` | `IOTYPE_VTECH_RM_SERIES_GET_VTECH_ID_REQ` | `0x7ec` | req 4B `0`; reply `vtechId` | The camera's VTech ID, expected to be the device identifier in a version-5 pairing QR (type `6`, `05-provisioning.md`). |

## Siren (siren-equipped models)

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x743` | `IOTYPE_VTECH_GET_SIREN_REQ` | `0x744` | not characterised | Reads the siren state. |
| `0x745` | `IOTYPE_VTECH_SET_SIREN_REQ` | `0x746` | not characterised | Turns the siren on/off. **Makes sound — owner present.** |
| `0x747` | `IOTYPE_VTECH_GET_SIRENVOLUMELEVEL_REQ` | `0x748` | not characterised | Reads the siren volume. |
| `0x749` | `IOTYPE_VTECH_SET_SIRENVOLUMELEVEL_REQ` | `0x750` | not characterised | Sets the siren volume. (Reply is `0x750`, not request + 1.) |

## Schedules

Separate from the mode-settings schedule (`0x769`/`0x770` above).

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x751` | `IOTYPE_VTECH_GET_SCHEDULESTATUS_REQ` | `0x752` | not characterised | Reads the schedule on/off status. |
| `0x753` | `IOTYPE_VTECH_SET_SCHEDULESTATUS_REQ` | `0x754` | not characterised | Sets it. |
| `0x755` | `IOTYPE_VTECH_GET_MOTIONDETECTIONSCHEDULE_REQ` | `0x756` | not characterised | Reads the motion-detection schedule. |
| `0x757` | `IOTYPE_VTECH_SET_MOTIONDETECTIONSCHEDULE_REQ` | `0x758` | not characterised | Sets it. |
| `0x771` | `IOTYPE_VTECH_SET_SCHEDULE_REQ` | `0x772` | not characterised | Sets a schedule. |
| `0x773` | `IOTYPE_VTECH_GET_SCHEDULE_REQ` | `0x774` | not characterised | Reads it. |

## Capability query

| Request | Name | Reply | Payload | What it reports |
|---|---|---|---|---|
| `0x852` | `IOTYPE_VTECH_RM_SERIES_GET_BU_CAPABILITY_REQ` | `0x853` | req 4B `0`; reply = boolean flags `cloudKvsUpload`, `customStreamQuality`, `eventListEx`, `eventVideoDownload`, `motionDetectZoneEx`, `oldestRecordTimeWithVideo`, `queryDatabaseId`, `timelinePlayPause`, `timelineSkip`, `userHeight`, and a `cloudRecordingVersion` integer (field order/sizes not characterised) | Finer baby-unit capabilities beyond the `DEVINFO` flags. `DEVINFO` `@53` bit 0 marks a camera that answers this (`70-device-info.md`; unconfirmed). |

## Breathing-sensor accessory (breathing-monitor models)

A Bluetooth breathing-sensor accessory pairs to the camera and reports over the session. The motion/rate
path is named:

| Request | Name | Reply | Payload | What it does |
|---|---|---|---|---|
| `0x876` | `IOTYPE_VTECH_BREATHING_MOTION_SWITCH_REQ` | `0x877` | `on`, `alert` | Enables breathing-motion monitoring and its alert. **State-changing.** |
| `0x879` | `IOTYPE_VTECH_BREATHING_MOTION_GET_REQ` | `0x880` | req; reply = motion state (layout not characterised; reply is `0x880`, not request + 1) | Reads the breathing-motion state. |
| `0x878` | `IOTYPE_VTECH_BREATHING_MOTION_SWITCH_TO_APP_NOTIFY` | — | not characterised | Camera-pushed switch state. |
| `0x941` | `IOTYPE_VTECH_BREATHRATE_NOTIFY` | — | breathing rate and status (layout not characterised) | Camera-pushed breathing rate. |

A further group, `0x828`–`0x844`, manages the paired Bluetooth device (device list, pairing, per-device
breathing- and rollover-alert settings, with per-parent-unit variants). These opcodes' **names are unknown**
and they are not characterised; the range is noted here only so it is accounted for.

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
