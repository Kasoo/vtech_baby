# Design: opt-in enhanced security

Status: **built** (`enhanced.py`, `repairs.py`, `CameraManager.async_enable_enhanced`) and run from Home
Assistant against a camera (`enhanced-live-test.md`): the offer, ignore and show again, the switch from
Repairs and the checks after it. The recovery it describes needs rewriting; see "The recovery procedure". The protocol is in the kit, `09-enhanced-activation.md`. This document
covers how the integration offers the switch to a user and runs it.

## What the user gets, and what it costs

A camera in plain mode lets anyone on the LAN who has the UID open an IOTC session. The AV login and every
control message then cross the LAN unencrypted, so any device on the segment can read them, the AV
password included. Enhanced mode adds two things. An **authKey gate** on the connect means a client
without the key gets no session. **DTLS** on the AV channel encrypts the login and the control traffic.

What it costs:

- **Undoing it takes the camera's pair button.** No message turns enhanced mode off by itself. With the
  camera in pairing mode, a SETPASSWORD with its own password returns it to plain and changes nothing
  else (kit 07 §4.3, 09 §5). Home Assistant doesn't offer that yet (`enhanced-recovery-plan.md`).
- **It applies to every client of the camera**, including the VTech parent handset. A handset on
  **4.2.1.2 or newer** presents the authKey on every connect, derived from the AV password it logs in
  with, so it reconnects on its own. This was confirmed on a real camera (4.2.5.9) with a 4.2.1.2
  handset: its live view kept working through the switch, and it reconnected after a power cycle. An
  older handset is unverified: it may be locked out until the camera is re-paired.
- **Credential changes behave as before.** A Wi-Fi change that sets a new AV password keeps the camera
  enhanced under the new password. The integration asks for the new credentials (reauth), just as it
  does in plain mode.

## Entry points: offered, dismissable, findable again

The feature is opt-in, so the integration offers it in two places and never acts on its own.

1. **A Repairs issue, `enhanced_available` (one per entry, fixable, severity WARNING, not persistent).**
   The manager raises it after a connect when all of these hold:
   - the session connected plain;
   - the model is a tested one (`TESTED_MODELS`);
   - the camera firmware from DEVINFO is `MIN_CAMERA_FW` (4.2.5.9) or newer.

   It is the proactive offer. A fixable issue has no description of its own: the fix flow's first screen
   explains it. **Ignore** is the rejection: Home Assistant keeps an ignored issue ignored
   across restarts and when the issue is raised again (`dismissed_version` survives `async_get_or_create`),
   and Repairs → "Show ignored" brings it back. The manager deletes the issue only when the camera
   connects enhanced or the entry is removed, never because the camera is offline. Deleting it would clear
   the user's "ignore".

   A camera on older or unknown firmware gets no issue. It can still be switched through the reconfigure
   menu if the owner confirms it ran enhanced before (kit 09 §7).

2. **Reconfigure menu option `enhanced`**, shown while the entry is plain. The user opens it on demand,
   and backing out is the rejection.

Both entry points run the same steps, from a mixin shared by the `ConfigFlow` (reconfigure) and the
`RepairsFlow` (`repairs.py`, `async_create_fix_flow`).

## The steps

`K` is the entry's AV password; `authKey = derive_authkey(K)`. The steps are in `enhanced.py`, and
nothing reaches the camera before the last one.

1. **`enhanced`** (the intro). It explains what enhanced adds, that it applies to the handset too, and
   that it is one way. It gives the recovery procedure (below) in full **before** any choice. It shows
   the camera's firmware next to the oldest version known to work. It aborts with `enhanced_not_connected`
   or `enhanced_already` when the camera isn't connected, or isn't plain.
2. **`enhanced_camera`**, only when the firmware is older than `MIN_CAMERA_FW` or unreadable. A checkbox
   reads "This camera has run in enhanced mode before". Left unticked, the flow aborts with
   `enhanced_camera_unsupported`.
3. **`enhanced_parent`**, a choice of exactly one:
   - no handset;
   - a handset on Parent Unit Version 4.2.1.2 or newer (Menu → Help → Product Info & Support);
   - an older handset, or one the user can't check, with the lockout risk accepted.

   With a handset in use, `0x75a` is read on submit and again just before the switch, and it **must be
   connected**. A connected handset
   holds the camera's current AV password, which the new key derives from. If it isn't connected, the form
   errors with `parent_not_connected`.
4. **`enhanced_confirm`.** It repeats the recovery steps. A required checkbox reads "I can reach the
   camera and the handset to re-pair them if I need to".
5. **`enhanced_run`**, a progress step. The switch is a task owned by the entry
   (`CameraManager.async_start_enhanced`); the flow only waits on it through `asyncio.shield`. So closing
   the dialog leaves the switch running, and a second flow (Repairs and Reconfigure at once) joins the
   running switch instead of starting another.
   1. Send `0x7ef` (20 zero bytes) on the manager's own session, which is connected plain with `K`, so
      the password is confirmed. Wait up to 5 s for `0x7f0`; its arrival is success and the body is not
      read. No reply is not taken as failure: the check decides.
   2. Store the entry as enhanced (`plain = False`, the derived authKey) at once. The camera restarts its
      sessions, and the manager's reconnect goes straight to enhanced.
   3. Connect with the derived key every `ENHANCED_RETRY_S` for up to `ENHANCED_VERIFY_S` (kit 09 §4). An
      enhanced connect means enhanced. A fall-back to plain (`-69`) means still plain, but only after a
      reply to the switch. Without one, the camera's state isn't known, so plain is final only at the
      deadline. An IOTC `-68` means locked out. An AV-layer refusal, or no answer, means try again, until
      "unknown" at the deadline.
6. **Outcome.**
   - **Enhanced:** `enhanced_available` is deleted. A plain session the camera kept is dropped so the
     manager reconnects enhanced. Reconfigure ends with `enhanced_enabled`; the Repairs fix ends with a
     created entry, which deletes the issue. With a handset in use, the manager reads `0x75a` once
     `PARENT_RECONNECT_S` (5 min) after the switch. If the handset isn't connected, it raises
     `parent_not_reconnected`: a persistent WARNING with the recovery steps. A later connect, or a `0x74f`
     push, that shows the handset on deletes it.
   - **Still plain:** the entry is restored, the offer stays, and the flow aborts with
     `enhanced_still_plain`.
   - **Locked out (`-68` with the derived key):** the flow aborts with `enhanced_locked_out`, giving the
     recovery steps. The persistent ERROR issue `enhanced_failed_<entry>` says the same (translation
     `enhanced_locked_out`), and the next successful connect deletes it. The manager's reconnect asks for
     new credentials (reauth) as well.
   - **No answer in time:** the flow aborts with `enhanced_unknown`, and the same issue (translation
     `enhanced_unknown`) says what to check and when to re-pair. The manager keeps trying, and the connect
     fallbacks settle the camera's mode once it answers, which deletes the issue.

   Each failure leaves its guidance in Repairs, because the dialog may have been closed.

## The recovery procedure (shown before the switch and on every failure)

The integration's text points at the README's "Enhanced security" section, which gives both routes
below. (It used to say to re-pair the camera from the handset, which a handset can't do while the camera
is its only one, kit 09 §7.) Running them from Home Assistant is planned (`enhanced-recovery-plan.md`).

What actually recovers each case (kit 09 §5 and §7):

1. **Back to plain** (the user wants out, or the camera is locked out with `-68`). The owner holds the
   camera's pair button as the manual describes; within the three minutes of pairing mode, a client
   connects without a key, logs in with the factory default password and sends SETPASSWORD. With the
   camera's own password, nothing else changes: Home Assistant and the handset carry on, plain. When
   locked out, any password works, and Home Assistant then needs it (Reconfigure).
2. **A handset that stopped connecting** while Home Assistant still connects. Home Assistant sets the
   camera's password to the factory default; the handset connects with it and re-keys the camera with a
   password of its own, and Home Assistant then needs the handset's new pairing QR (Reconfigure).

Both run with the `vtech-link` command (`recover`, `bridge`; recovery plan Part 4), not yet from Home
Assistant. **Keep the handset switched off while the camera is in pairing mode**: a handset that connects
then sends its own password, which ends pairing mode with the camera plain (kit 09 §7).

## Connection changes needed alongside (independent of the UI)

All built: the first in `d9bb012`, the rest with the flow.

- **A plain hint must fall back to enhanced on `-68`.** This mirrors today's `-69` fallback. Without it,
  an entry stored plain fails with `-68` and goes to reauth once its camera is enhanced, and it fails
  again on any re-add. That case arises from:
  - activation by a handset or another tool;
  - a timed-out switch (no `0x7f0`) that took effect anyway;
  - a handset that keeps handing out a plain-format QR after the switch.

  `LinkSession._open`: when the session is plain and the result is `iotc_rejected/auth_key`, retry once
  with `derive_authkey(K)`, enhanced. The manager then sets `plain = False` on the entry, as it sets
  `True` today.
- **The authKey for a plain entry** is derived by the session when it switches to enhanced. `provision`
  keeps an empty key for a plain camera, matching the kit's reference client.
- **`ops.ACTIVATE_ENHANCED = Op(0x7EF, ..., lambda: bytes(20), reply=0x7F0)`**, with any reply counting as
  success. The opcode reference names it.
- **`const.MIN_CAMERA_FW = "4.2.5.9"`, `MIN_PARENT_FW = "4.2.1.2"`**, with the dotted numeric compare
  from the kit tool (`fw_at_least`).

## Tests

`tests/test_integration.py`, "Enhanced security". The fake camera answers `0x7ef`, and a hook makes it
switch: it wants our key or another one, and it drops its sessions just after replying.

- The offer is raised for a plain camera on supported firmware, and not for an enhanced camera or for
  4.2.5.8. An ignored offer stays ignored across a reconnect.
- Reconfigure runs the switch: `0x7ef` sent, the entry stored enhanced, the offer deleted, the manager
  reconnects enhanced, and no handset report while the handset stays on.
- The handset must be connected (`parent_not_connected`). "No handset" skips the check.
- A handset that doesn't come back is reported, and the report ends on its `0x74f` push.
- No reply, and the camera still plain: the entry is restored and the offer kept.
- The camera keyed to another password: `enhanced_locked_out`, plus the ERROR issue.
- Old firmware needs the owner's word that the camera ran enhanced before.
- The Repairs fix runs the same steps. The issue is deleted, though by the manager on success, so the
  test doesn't show that Repairs' own deletion works.
- Closing the dialog mid-switch: the switch completes and leaves its issue.
- No answer after the switch: `enhanced_unknown`, and the issue clears once the camera connects.
- No reply, then a late switch: counted as enhanced.
- A handset that disconnects before the switch stops it, and nothing is sent.
- Removing the entry drops its issues. An offer that outlives its entry ends cleanly when fixed.
- The `-68` connect fallback: `test_link_session.py` and `test_integration.py` (from d9bb012).

## Open points

- **Recovery isn't in Home Assistant.** Both routes in "The recovery procedure" have been run on a real
  camera, with the kit's tools. Plan: `enhanced-recovery-plan.md`.
- **Pairing mode looks like changed credentials.** A camera in pairing mode answers result 6 and refuses
  the stored password, so the connect falls back to plain, is refused, and starts reauth, though nothing
  has changed and the camera goes back to normal when pairing mode ends. Known issue in
  `design-notes.md`; the fix is part of the plan.
- **A round trip to plain and back stranded the handset once** (2026-12-07): it froze while the camera was
  plain, and later held none of the camera's password. The handset's firmware gives no way for a login to
  lose a password (kit 09 §7), so how it got there is not reconstructed; repeated handset "Reset Settings"
  that day are the likeliest part of it. Live tests B and D cover a round trip with the handset off and on.
- **A handset connected over the camera's SoftAP may not count.** The Parent unit sensor read off while
  a handset showed live view in peer-to-peer mode, and on once it was back on the home network. Seen
  once. If `0x75a` ignores SoftAP sessions, the five-minute check reports a working peer-to-peer handset
  as gone, and the `parent_not_reconnected` text should say so.
- **The five-minute handset check hasn't been run live.** The live test switched with "no handset", the
  handset being down at the time.
- **No-handset owners can switch.** Their lockout would need the camera to derive its key from a password
  other than the one Home Assistant just logged in with, so the risk is small. Their way back is recovery
  route 1.
- **`0x75a` = 1 is taken to mean the handset holds a live session**, and so the current password.
- **A handset session that survives the switch.** If it does, `0x75a` never drops, and the five-minute
  check passes without showing that the handset can connect afresh. A 4.2.1.2 handset was shown to
  connect afresh after a power cycle, so this matters only for older handsets.
- **Stale stored passwords can't reach the switch.** `0x7ef` goes out only on the manager's live plain
  session, which logged in with the stored password.
