# Design: opt-in enhanced security

Status: **proposal, not built.** The protocol is in the kit, `09-enhanced-activation.md`. This document
covers how the integration offers the switch to a user and runs it.

## What the user gets, and what it costs

A camera in plain mode lets anyone on the LAN who has the UID open an IOTC session. The AV login and every
control message then cross the LAN unencrypted, so any device on the segment can read them, the AV
password included. Enhanced mode adds two things. An **authKey gate** on the connect means a client
without the key gets no session. **DTLS** on the AV channel encrypts the login and the control traffic.

What it costs:

- **One way over the network.** No message turns enhanced mode off. The only way back is to re-pair the
  camera, which takes the camera's pair button and the handset's pairing menu.
- **It applies to every client of the camera**, including the VTech parent handset. A handset on
  **4.2.1.2 or newer** presents the authKey on every connect, derived from the AV password it logs in
  with, so it is expected to reconnect on its own. The switch itself has been run on a real camera
  (4.2.5.9, with a 4.2.1.2 handset paired), and the handset's live view kept working afterwards. A
  **fresh** connect by the handset after the switch has not been observed yet (see "Open points"). An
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

   It is the proactive offer. **Ignore** is the rejection: Home Assistant keeps an ignored issue ignored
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

`K` is the entry's AV password. `authKey = derive_authkey(K)`.

1. **`enhanced_intro`.** The form shows:
   - what enhanced adds;
   - that it applies to the handset too;
   - that the change is one way, with the recovery procedure (below) in full, **before** any choice is
     asked for;
   - the facts in hand: camera model and firmware ("supported" or "older than 4.2.5.9, unverified"), and
     whether a parent handset is connected right now (GET_PARENT_ACTIVE, `0x75a`).
2. **`enhanced_camera`**, only when the firmware is older than 4.2.5.9 or unknown. A checkbox reads "This
   camera has run in enhanced mode before". Left unticked, the flow aborts with `camera_unsupported`.
3. **`enhanced_parent`**, a choice of exactly one:
   - "I don't use a VTech parent handset with this camera";
   - "My handset's Parent Unit Version is 4.2.1.2 or newer". The handset shows it under Menu → Help →
     Product Info & Support;
   - "My handset is older, or I can't check. I accept it may stop connecting until I re-pair the camera".

   With the handset in use (the second and third choices), **the handset must be connected now**
   (`0x75a` = 1, re-read on submit). A handset that is logged in holds the camera's current AV password,
   which is the password the camera derives its authKey from. If it is not connected, the form errors
   with `parent_not_connected` and tells the user to switch it on and wait for the picture.
4. **`enhanced_confirm`.** It repeats the recovery steps, and a required checkbox reads "I can reach the
   camera and the handset to re-pair them if this goes wrong".
5. **`enhanced_run`, a progress step.** On the executor, in order:
   1. Pause the manager: close its session, keep reconnects off, and close the live view.
   2. Connect plain with `K`. If the connect does not land plain, stop with `already_enhanced`. Read
      DEVINFO.
   3. Send `0x7ef` (20 zero bytes) and wait up to 5 s for `0x7f0`. Its arrival is success; the body is
      not read.
   4. Close, wait for the camera to come back, then run kit 09 §4's verify ladder with an enhanced
      session (authKey + DTLS).
   5. Resume the manager with the result.
6. **Outcome.**
   - **Enhanced:** update the entry (`plain = False`, `authkey = derive_authkey(K)`), reload it, delete
     `enhanced_available`, and finish with "done". If a handset was connected in step 3, the manager
     watches `0x75a` / push `0x74f` for `PARENT_RECONNECT_S` (proposed 5 min). If the handset does not
     come back, it raises `parent_not_reconnected`: a WARNING with the recovery steps, deleted when the
     handset connects.
   - **Still plain (`-69`, or no `0x7f0`):** abort `not_activated`. Nothing changed.
   - **Locked out (`-68` with the derived key):** abort `locked_out` with the recovery steps, and raise a
     persistent ERROR issue that says the same.
   - **Unreachable after the switch:** abort `unknown_state`. The manager keeps retrying, and with the
     connect change below it settles the camera's mode on its own once the camera answers.

## The recovery procedure (shown before the switch and on every failure)

1. Put the camera back into pairing: hold its pair button as the manual describes (or factory-reset
   it), then pair it from the handset's pairing menu. This returns the camera to plain mode.
2. Pairing gives the camera a new AV password. The integration then asks for new credentials (reauth):
   paste the handset's pairing QR, or type the password.
3. Without a handset: re-pair with the kit's Wi-Fi pairing tool (`07-wifi-pairing.md`). *To be written
   up for users before this ships; until then, the third parent choice and "no handset" both assume a
   handset is available for recovery.*

## Connection changes needed alongside (independent of the UI)

- **A plain hint must fall back to enhanced on `-68`.** This mirrors today's `-69` fallback. Without it,
  an entry stored plain fails with `-68` and goes to reauth once its camera is enhanced, and it fails
  again on any re-add. That case arises from:
  - activation by a handset or another tool;
  - a timed-out switch (no `0x7f0`) that took effect anyway;
  - a handset that keeps handing out a plain-format QR after the switch.

  `LinkSession._open`: when the session is plain and the result is `iotc_rejected/auth_key`, retry once
  with `derive_authkey(K)`, enhanced. The manager then sets `plain = False` on the entry, as it sets
  `True` today.
- **`provision`** derives the authKey for plain cameras too, so every entry holds one. `plain` stays as
  the hint for which mode to try first.
- **`ops.ACTIVATE_ENHANCED = Op(0x7EF, ..., lambda: bytes(20), reply=0x7F0)`**, with any reply counting as
  success. The opcode reference names it.
- **`const.MIN_CAMERA_FW = "4.2.5.9"`, `MIN_PARENT_FW = "4.2.1.2"`**, with the dotted numeric compare
  from the kit tool (`fw_at_least`).

## Tests

- `fake_link`:
  - a `0x7ef` handler that flips `plain_camera` to False;
  - knobs for no reply, for a lockout (the camera keyed to a different `K`), and for coming back late;
  - `0x75a` on and off.
- Flow tests:
  - each outcome above;
  - the camera-attestation and parent-choice gates;
  - the `parent_not_connected` error;
  - the manager paused and resumed.
- Issue lifecycle:
  - raised plain and eligible;
  - not raised on old firmware;
  - an ignore survives a reconnect and a restart;
  - deleted on enhanced;
  - kept while the camera is offline.
- Connect fallback: plain hint plus `-68`, then enhanced, then the entry updated.

## Open points

- **Before shipping: confirm a fresh handset connect.** Power-cycle the handset with the camera
  enhanced, then check that it shows live view and that `0x75a` reads 1 again. Until that is done, the
  handset-version choice is only "expected to keep working".
- **Recovery has not been run.** Re-pairing an enhanced camera back to plain has not been done on a
  real camera.
- **Stale stored passwords.** If the AV password has changed since the entry was saved, the plain connect
  in step 5.2 fails with an AV-login refusal. Stop there with `invalid_auth`, ask for new credentials
  first, and never send `0x7ef` on unconfirmed credentials.
- **The switch's effect on open sessions.** After `0x7f0` the camera restarts its IOTC login and the
  integration's session drops. Whether the handset's session drops too, or carries on as before, is not
  settled. The enhanced verify succeeded within about 20 s of the reply.

- `0x75a` = 1 is taken to mean the handset holds a live session with the camera, and so the current
  password. Confirm on the camera.
- A handset whose own enhanced flag is unset is expected to keep handing out a plain-format (version-1)
  QR after the switch. So re-adding or reauthing from its QR yields a plain-marked entry for an enhanced
  camera. The `-68` connect fallback is what makes that work, so it ships first.
- How long the handset takes to reconnect after the switch, which sets `PARENT_RECONNECT_S`. If the
  handset's held session survives the switch, `0x75a` may never drop, and the reconnect watch proves
  nothing until the handset reconnects for some other reason.
- Recovery without a handset (step 3 above) needs a user-facing write-up first.
