# Design notes

Decisions behind the integration, the map from entities to protocol opcodes, the open protocol questions
and the known issues.

## Decisions
- **The module runs in Home Assistant's process** (decided 2026-10-24, done 2026-10-29). The worker
  process existed to keep the vendor's C libraries' crashes out of HA; with only Rust left, a panic
  unwinds into an exception instead. What could still take HA down is a stack overflow, an abort (an
  allocation failure, a panic during unwind) or a bug in a dependency's `unsafe` code (dimpl,
  RustCrypto SIMD); `vtech-link-core` itself is `forbid(unsafe_code)`. Tag `worker-process-v1` is
  the last state with the worker.
- **One hub per HA process** serves every camera. A config entry's manager gets its live view and
  talk-back from the hub; they run on whichever session the manager last connected with `media=True`.
- **The live view is served by the hub** (MPEG-TS over HTTP on 127.0.0.1, its own threads, off the
  event loop). The server lives as long as the hub, so the URL (port and token) HA's go2rtc has
  registered survives entry reloads.
- **`vtech_lan/` is a rewrite, not a wrapper, of the reference client.** The client reads replies inline
  and initialises the SDK per session; HA needs one reader thread per channel and one init per process.
- **Pushes drive state** (`local_push`). GETs run on connect, after a reconnect, on the keepalive, and to
  confirm a write.
- **LAN-only, always.** vtech-link implements only LAN-direct sessions: it sends only to directly
  attached IPv4 subnets (host or directed broadcast) or 255.255.255.255, never resolves names, and has
  no P2P or relay path. `lan_only_stats()` counts refused sends (`vtech-link-design/00-requirements.md`, R5).
- **Several cameras share one module** per process (`vtech_lan.link.load()`).
- **`vtech-link` comes from PyPI** (decided 2026-11-06): HACS installs one zip on every host and pip picks
  the wheel for the arch and libc, so no binaries live in git. In a container, Home Assistant installs
  requirements into the container, so it fetches the wheel again each time the container is recreated.
- **The security mode starts from the pairing QR and is settled by the camera** (2026-11, both ways
  2026-12). A version-5 credential of type 5 reads as enhanced (authKey + DTLS), type 4 and every
  version-1 record as plain (no authKey, no DTLS); the entry stores it as `plain` (absent = enhanced, so
  older entries need no migration). The tag is only a hint: a handset that never switches cameras to
  enhanced lists an enhanced camera as plain. So `LinkSession._open` switches once on refusal. `-69` to an
  authKey connect reconnects plain. `-68` to a keyless connect reconnects enhanced, with the authKey
  derived from the same AV password. The manager then rewrites the entry in the mode that connected (and
  the authKey with it). A `-68` to an authKey connect is a wrong password and goes to reauth.
- **Enhanced security is opt-in, offered and never applied unasked** (2026-12). Support is DEVINFO `@52`
  bit 0, not a firmware version (version series differ between models). A supported camera of any
  model connected plain gets a fixable Repairs issue; if DEVINFO is too short to say, the steps ask whether it
  has run enhanced before. The steps say that the switch has been tried only on the RM5754HD. Ignoring it is the refusal, and it stays findable under
  "Show ignored". The camera's Reconfigure menu offers the same steps. The steps show the recovery before
  any choice. A handset in use must be connected during the switch, so it holds the password the key
  derives from. Design, steps and outcomes: `enhanced-opt-in.md`.
- **One config entry per camera, also for a QR with several** (2026-11). The config flow lists the QR's
  cameras that aren't configured yet and offers a picker when more than one is left; the same QR adds
  the next. Cameras are matched by UID, never by the QR's camera index, and reauth takes the record with
  the entry's UID.
- **A QR is read as far as it goes, and says what it couldn't use** (2026-12). Both device-type keys (VT, LF)
  are tried, and the version-3 key for a version-3 QR. A camera the QR lists without a UID and password is
  named in the picker (or the error, if none has them), with a pointer to the cloud helpers; a type repeated
  under one camera index is not merged. Versions 2-4, never seen from a camera, are recognised and
  reported but not provisioned until one is seen from a camera. Type 8 is the model name, not a reason to
  skip a camera.
- **Credentials from a QR or typed** (2026-11). Setup, reauth and reconfigure each offer the pairing QR
  or a typed UID and AV password. Typed credentials are tried as an enhanced camera and fall back to plain
  on `-69`, so the user never chooses a mode. The cloud route stays outside the integration, as a helper
  the user runs by hand (`tools/vtech_cloud_credentials_pro.py`, `CREDENTIALS.md`).
- **Version 2 config entries** (2026-10): version 1 ran on the vendor's SDK and stored its directory;
  `async_migrate_entry` drops it and deletes the extracted and patched libraries under the HA config
  directory.

## Entity map

| Entity | Platform | Write | Read / state |
|---|---|---|---|
| Night-light (colour) | `light`, RGB, on a camera that answers `0x7c6` and not `0x7a0` at setup. A plain `turn_on` restores the last colour (white at first); brightness is fixed at 255 and a brightness-only change snaps back. Untested on a camera. | `0x7d4` `0x20,R,G,B` / `0` off (ack `0x7d5`) | `0x7c6` |
| Night-light | `light` on a camera that answers `0x7a0` at setup. The setup probes both lights with their GETs (`manager.probe_night_light`) and settles the kind once; a camera that answers neither has none. DEVINFO's colour-light bit isn't used, and there is no model list: the answer decides. Colour temperature only, 500–2900 K: red 500, orange 1700, yellow 2900 (band edges 1100 / 2300). A request snaps to the nearest preset; brightness is fixed at 255; a plain `turn_on` restores the last colour. An unchanged result is re-sent as a forced state write so the dialog's sliders snap back. | `0x7a2` (ack `0x7a3`) | `0x7a0`; push `0x7ac` sub 0 |
| Status LED | `switch` (wire flag inverted: 1 = off) | `0x711` (ack `0x712`) | `0x709 → 0x710`; push `0x7ac` sub 8 |
| Night vision | `select` Auto / On / Off | `0x715` (ack `0x716`) | `0x713` |
| Night vision active | `binary_sensor` | — | push `0x785` |
| Resolution | `select` 1080p / 720p; 1080p refused while the parent unit is on (it would replace the stored preference) | `0x320` | `0x322`; re-read after a write and 3 s / 10 s after each `0x74f` |
| Parent unit active | `binary_sensor` | — | `0x75a`; push `0x74f` |
| Wi-Fi signal | `sensor` %, diagnostic | — | `0x7a8` `word0`; at connect, then every `WIFI_POLL_S` (600 s) |
| Internet access | `binary_sensor` connectivity, diagnostic: whether the camera itself reaches the internet (off when its WAN is blocked) | — | `0x7a8` `word2`, as above |
| Temperature | `sensor` °C | — | `0x733 @0`; push `0x738` |
| Temperature state | `sensor` enum ok / too_hot / too_cold | — | push `0x738 @8` |
| Temperature alerts | `switch` | `0x74d` (ack `0x74e`) | `0x74b`; push `0x7ac` sub 2 |
| Temp alert above / below | 2 × `number` °C, 0.1 step (×10 on the wire) | `0x74d` | `0x74b` |
| Motion sensitivity | `select` Off / Low / Medium / High | `0x7a6` (keeps the record flag) | `0x7a4` |
| Sound detection | `switch` | `0x7b2` (ack `0x7b3`) | `0x7b0` |
| Sound sensitivity | `sensor`, read-only (set on the parent handset) | — | `0x734 @16`; re-read on `0x738` |
| Notification interval | `select` Default / 1 / 3 / 5 / 10 / 30 min / Never | `0x790` | `0x792 → 0x793` |
| Lullaby timer | `select` 15 / 30 / 60 min / Non-stop | `0x731` word1 | `0x734 @12`; push `0x7ac` sub 0x15 |
| Pan left / right, Tilt up / down | 4 × `button`. A press sends one short step (`1`/`2`/`3`/`6`), which the camera ends by itself after about 0.25 s, then a stop after 0.5 s (`MOVE_STEP_S`), which changes nothing by then; presses run one after another. Enabled when DEVINFO reports pan and tilt; created disabled otherwise, including on older firmware whose DEVINFO doesn't say. | `0x1001` `1`/`2`/`3`/`6`, then `0x1001` stop (neither acked) | — |
| Alerts | `event` motion / sound / too_hot / too_cold | — | push `0x1fff` |
| Motion, Sound | 2 × `binary_sensor`, auto-off after the notification interval + 15 s (min 30 s) | — | push `0x1fff` |
| Speaker | `media_player`. Sources = the 10 lullabies; stop; volume 0–5 (5 = 1.0; the range is unconfirmed). Play / announce media (TTS, media sources, http(s) URLs) as talk-back, decoded as it plays (PyAV); `play_media` returns when the media has played, new media replaces old. Media stops a lullaby; an announcement restarts it afterwards. Sound alerts from either are tagged self-triggered. | Lullaby `0x735` (ack `0x736`); volume `0x731` word2; talk-back `0x32a`, `0x820`, `0x301`, `0x350`, AV server channel, stop `0x351` (`0x300` if the live view runs) | `0x734 @4`, `@20`; push `0x7ac` sub 1, `0x14` |
| Talk card | `custom:vtech-talk-card` (`frontend/`, loaded on every dashboard by `talk.py`): hold to talk. Websocket subscription `vtech_baby/talk` (`entity_id`, `sample_rate`); event `ready` gives a binary handler id, then binary messages of 16-bit mono PCM, an empty one to end; last event `end` or `error`. The audio plays with `play_media` (announce), content id `vtech_baby_talk:<id>`: the speaker takes the talk's audio from memory (`vtech_lan.audio.LiveAudio`) and decodes it as it arrives, with no HTTP, so a reverse proxy in front of HA can't block it. Ends on release, unsubscribe, disconnect, 3 s without audio or 120 s. Any user with control of the speaker; one talk at a time per speaker (`busy`), since replacing an announcement loses the lullaby it would resume. | as the speaker | — |
| Live view | `camera` (`STREAM`): loopback MPEG-TS (H.264 + AAC); snapshots from keyframes | — | media path |
| Connection | `sensor` enum lan / p2p / relay, diagnostic | — | the link's session |
| Security mode | `sensor` enum enhanced / plain, diagnostic: how the session connected (authKey and DTLS, or neither, after the fallback on `-69`) | — | the session |
| Device | device registry | — | `0x330 → 0x331` model / vendor / firmware |

Deliberately not exposed: daylight saving (`0x727`/`0x729`), timezone (`0x3a0`), `0x7ba`.

## Open protocol questions
- No ack is known for `0x790` (notification interval SET): it's fire-and-forget, confirmed by re-reading
  `0x792`.
- What `0x321` carries when the camera refuses `quality = 2` while the parent unit is on is unknown;
  every resolution write is confirmed by re-reading `0x322`.
- Ack encodings differ per opcode (`0x7a3` = 1 byte `01`; `0x712` = `int@0 = 0`; `0x716` = `int@0 = 1`;
  `0x728` = `word1 = 0`; `0x732` = `int@0 = 1`), so each op in `ops.py` has its own success check.
- The real length of notification interval index 0 ("default"), and whether index 6 ("never") also stops
  `0x1fff` pushes to LAN clients.
- Plain mode is confirmed live for the connect, login, device info and parameter reads; its live view
  (key exchange, media) and talk-back run in the simulator only. Whether a version-1 QR can belong to
  an enhanced camera is unconfirmed (`vtech-lan-kit/docs/05-provisioning.md`); such a camera would
  reject the keyless connect with `-68` and land in reauth.
- A plain link ignores a short LAN reply and waits for the long one; the owner's plain camera sends the
  long one. A plain camera that answered only with a short reply would look unreachable.
- Whether a genuinely rotated (old) authKey gets the same explicit `-68` reject as an arbitrary wrong one.
  The manager assumes it does: only `AuthFailed` starts reauth, and an unreachable camera (no search
  reply) is retried forever. Stale credentials that went silent instead would show as a camera that
  never comes back.

- The colour night-light's state is read at connect and after a write only: whether the camera pushes a
  change made on the handset is unknown, so one shows in HA after the next full re-read or reconnect.
- The night-light kind is settled once per setup, by which GET answers. If the camera doesn't answer for another
  reason at that moment, it has no light entity until the entry is reloaded. Each unanswered probe adds a request
  timeout to the setup. The probe shows what the firmware implements, not what is fitted, so a
  camera whose firmware is shared with other models could get a light entity that does nothing.
- Pan and tilt (`0x1001`) are confirmed on the RM5764V2 only, whose DEVINFO reports them. The buttons use
  `1`/`2`/`3`/`6`, a short step the camera ends by itself after about 0.25 s. `0x3c`–`0x3f` run for about
  1.5 s, and cutting either kind short with a stop is racy and gives unpredictable movement (kit `30`), so
  `MOVE_STEP_S` must stay longer than the step. A `0x3c`–`0x3f` left to finish would suit a "large step"
  control. `tools/ptz_lab/` measures all this on a camera. The RM5754HD has no motor: it accepts `0x1001`
  silently, and its DEVINFO says so, so its buttons are created disabled. Also unknown: what the
  motor does at the end of its travel, and whether a movement disturbs the live view. With one session streaming and a second one moving the camera, the
  first stopped bringing video for 10–25 s after three of ten movements; whether the cause is the
  movement or the second session hasn't been separated.

## Known issues
- **Post-connect IOCtrl stall.** Occasionally, a `0x731` write within about a minute of (re)connecting is
  followed by ~35–40 s with no replies. The session isn't lost and recovers by itself; the cause is
  unknown and a standalone repro (`tests/live/probe_stall.py`) hasn't triggered it. It happened in HA
  with a speaker volume write (`0x731` word2) about 25 s after the connect: for the next ~30 s,
  `0x32b` (talk-back's audio format) and `0x736` (lullaby) got no reply. Re-reads keep their
  previous values and stop after two timeouts, and a write during the stall fails cleanly. What a full
  read timed out on or skipped is read again 30, 60 and 120 s later (`UNREAD_REREAD_S`); a read at
  reconnect keeps those fields' values from before the session was lost until then.
- **An unanswered password check is ambiguous.** The camera answers a wrong AV password with silence in
  the DTLS handshake (`av_auth_failed`/`dtls_silent`, `AuthUnanswered`), and a lost reply looks the
  same. The manager starts reauth only after three in a row (`AUTH_UNANSWERED_TRIES`): at setup they
  are tried back to back, on reconnect with the usual backoff. An explicit rejection (a DTLS alert, a
  refused login that is not pairing mode, a wrong authKey) starts reauth at once. The config flow's
  probe isn't retried.
- **Pairing mode is waited out, not reauth.** While the owner has the camera in pairing mode (about three
  minutes) it answers an authKey connect with result 6 and accepts only the factory default password
  (kit 07 §2), so the stored password is refused though it is still right. After a refused plain login
  the session tries one keyless login with the factory default; if the camera takes it, the session closes
  it unused and raises `PairingMode`. The manager then retries every 15 s (`PAIRING_MODE_RETRY_S`) and
  starts reauth only once the camera has taken only the default for over five minutes
  (`PAIRING_MODE_GRACE_S`; the start is kept per entry in `hass.data`, so it spans setup retries). The
  config flow says the camera is in pairing mode instead of "invalid credentials". The extra login is
  harmless: the camera has no lockout on refused logins, and a login doesn't change its pairing state
  (kit 07 §2). It must stay unused: a SETPASSWORD on it would turn an enhanced camera plain.
- **A live view that stops bringing video is ended** after 15 s (`NO_VIDEO_S`), like one that brings no
  first keyframe within 10 s: subscribers get end of stream, and the next one sends STOP and START
  again. The loopback HTTP handler doesn't watch its client; it relies on the stream ending.
- **A native crash in the module kills Home Assistant** (see "Decisions" for what can still cause
  one). A Rust panic doesn't: it loses that camera's session, which reconnects.
