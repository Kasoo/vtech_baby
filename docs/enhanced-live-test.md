# Plan: live tests before releasing enhanced security

The opt-in switch is on `main` and unreleased. The run of 2026-12-07 (Results, below) showed the switch from
Repairs works, but it switched with "no handset", and its plan's way back to plain (re-pair from the handset)
turned out to be impossible. This plan covers what that run left open:

- **A.** Pairing mode while Home Assistant runs: no reauth (recovery plan Part 1), and how soon the NAS can
  reach the camera in pairing mode (decides whether Part 2 is worth building).
- **B.** The way back to plain (route P in `enhanced-recovery-plan.md`) with the handset kept off, then
  whether the handset reconnects to the plain camera. Last time it froze.
- **C.** The switch with the handset connected, and the five-minute handset check.

**Needs:** the RM5754HD on firmware 4.2.5.9 or newer; the parent handset on 4.2.1.2 or newer; the owner at
the camera and the handset throughout; a laptop with the `vtech-link` CLI and the camera's credentials,
able to join the camera's SoftAP (as on 2026-12-07); the NAS instance.

**Start and end state:** camera enhanced, handset connected, Home Assistant connected. The camera is out of
service only during the pairing-mode windows (about three minutes each).

## Before touching the camera (no downtime)

**0. Install the build.** Copy `custom_components/vtech_baby` from `main` into the instance's
`custom_components/` and restart Home Assistant. The installed `vtech-link` stays. If the integration came
from HACS, reinstall it through HACS after the test.

**1. Baseline.** Entities live, Security mode sensor `enhanced`, Parent unit sensor on, no vtech_baby issue in
Repairs, Reconfigure shows no switch option.

## A. Pairing mode while Home Assistant runs (handset off)

**2. Switch the handset off.** It stays off until step 5.

**3. Make the pairing gesture** (hold the pair button while powering the camera on, until "Ready to start
pairing"; the light blinks green and orange). Note the time. Send nothing to the camera. From the NAS, run
a LAN search every 2 s and note when the camera first answers.

- **Pass:** Home Assistant logs that the camera is in pairing mode, starts no reauth, and its entities come
  back by themselves once pairing mode ends (180 s after the gesture). The camera is still enhanced.
- **Record:** seconds from the gesture to the first LAN answer.

**4. Repeat step 3 twice** for the timing. If the NAS reaches the camera with at least a minute of pairing
mode left each time, Part 2 (route P from Reconfigure, over the LAN) is viable. Otherwise route P needs the
SoftAP, which is Part 4's tool.

## B. Back to plain, handset still off

**5. Route P.** Make the gesture. Within the window, from the laptop (on the LAN if step 4 says so, else on
the camera's SoftAP): a keyless connect, log in as `admin` with the factory default, and send `0x332` with
the camera's current password as the new one.

- **Pass:** `0x333` result 0. Home Assistant reconnects plain with no reauth, the Repairs offer appears, and
  the Security mode sensor reads `plain`.

**6. Switch the handset on.**

- **Pass:** it connects to the plain camera and shows live view, and keeps it for ten minutes with no freeze.
  The Parent unit sensor reads on.
- **Fail (handset frozen or not connecting):** record it, recover the handset with the bridge (route B, as on
  2026-12-07) and stop. The advice to keep the handset off during pairing mode is then not enough.

## C. Switch with the handset connected

**7. Run the fix from Repairs** with the handset showing live view. Choose "a handset on 4.2.1.2 or newer",
tick the confirmation, and note whether the handset's live view keeps playing or recovers on its own.

**8. Check the result.** Diagnostics `plain: false`, entities live, Security mode sensor `enhanced`,
Reconfigure no longer offers the switch.

**9. Wait five minutes.** No "parent handset hasn't reconnected" issue; the Parent unit sensor reads on.

**10. Power-cycle the handset.** It reconnects by itself and shows live view.

## Left out, and why

- **The switch from Reconfigure.** It runs the same steps as the Repairs fix and is covered offline.
- **The failure outcomes** (locked out, no answer, still plain, handset gone). They can't be caused safely
  on a working camera. The offline tests cover each of them.
- **The reset gesture (route X).** It deletes the camera's recordings and settings; run it separately, with
  the owner's say.
- **The bridge from Home Assistant (Part 3).** Not built.

## Risks

- **The handset is stranded** (step 6 or 10): recover it with the bridge by hand, as on 2026-12-07. If the
  camera then leaves the home Wi-Fi, "Configure Wi-Fi" on the handset brings it back.
- **The camera locks out** at step 7: route P over the SoftAP, with the password Home Assistant holds.
- **Step 5 misses the window:** pairing mode ends with no change; make the gesture again.

## Results

Record each step's outcome here, then update "Open points" in `enhanced-opt-in.md` and the text the
integration shows.

### Run of 2026-12-07

Run against an earlier version of this plan; its step numbers are that version's: 0–1 install and
baseline, 2 re-pair from the handset, 3 new credentials, 4–6 the switch from Repairs, 7 the five-minute
handset check.

- **Step 0: pass.** `main` at `72eee22` installed on the NAS instance over HACS 0.4.0, HA restarted,
  module `0.4.0+c4f39f37ffa2` kept.
- **Step 1: pass.** Camera RM5754 on firmware 4.2.5.9, enhanced: entry loaded and entities live, Security
  mode sensor `enhanced`, diagnostics `plain: false`, no vtech_baby Repairs issue, and Reconfigure offers
  only `update_qr` and `update_manual`. The camera had dropped off Wi-Fi shortly before the install
  (unrelated, still on 0.4.0) and connected once it was back.
- **Step 2: blocked, camera unchanged.** The camera entered pairing mode by the gesture (hold the pair
  button at power-on until "Ready to start pairing"; the light blinks green and orange). The handset's
  "Add baby unit" reported "No baby unit found", so pairing timed out. While in pairing mode the camera
  answered `NoKeyAuth`, and the integration's plain fallback was refused (`login_rejected: 3`), which
  started reauth. After the timeout the camera was enhanced again with the old credentials: a CLI
  connect with them worked, a plain connect with the factory default password got an authKey refusal,
  and reloading the entry reconnected it. So a pairing that times out does not return the camera to
  plain mode.
- **Handset, after its "Reset Settings":** it still lists the camera as BU#2 (it can't be removed
  while it is the only one) and sits in peer-to-peer mode without connecting, though the camera's
  SoftAP is up.
- **Re-pair from the handset is not possible here.** The handset's "Add baby unit" skips a camera it
  already holds (it matches the SoftAP name against its paired cameras), and "Remove baby unit" is
  refused with only one camera paired. Its "Reset Settings" keeps the paired cameras and clears only
  its home Wi-Fi settings, which put it in peer-to-peer mode. It then failed to connect while powered
  from a PC's USB port, and connected on battery away from the PC; "Configure Wi-Fi" from there
  restored home-Wi-Fi mode, and the camera stayed enhanced and connected to Home Assistant throughout.
  The plan's step 2 needs another way to return the camera to plain (`enhanced-opt-in.md`, "Open
  points"). Steps 3–7 not run.
- **Ways round step 2** (SETPASSWORD in pairing mode, or a fake baby unit): `TODO.md`, item 0c.
- **Steps 2–3 by another route: pass.** Pairing gesture on the camera; in pairing mode it left the home
  Wi-Fi this time, so the client joined its SoftAP. There the camera took a plain connect and the AV login
  `admin` / factory default; `0x332` with new = the current password replied `0x333` result 0. The camera
  went plain with its password unchanged, no reboot, and rejoined the home Wi-Fi within a minute. Home
  Assistant saw `NoKeyAuth`, reconnected plain with the stored password, set the entry plain and raised
  the Repairs offer (`enhanced_available`), with no reauth. Security mode sensor: plain.
- **Steps 4–6 from Repairs: pass** (17:35). The camera took `0x7ef`, HA verified enhanced and
  reconnected, the offer cleared, diagnostics `plain: false`, Reconfigure no longer offers the switch.
  The handset option refused with "parent not connected" while the handset was down, so the run used "no
  handset" and step 7 did not run.
- **The handset did not survive the round trip.** While the camera was plain it froze mid-session, and
  after resets it could not reconnect to the enhanced camera. A decrypted capture of the camera's SoftAP
  (a Pi 3B+ with nexmon next to the camera) showed why: the handset sends LAN searches with an authKey,
  cycling through four (from its stored passwords and the factory default), and the camera answers each
  `0x602` with result 5 (wrong authKey). None was derived from the camera's password. A handset with no
  matching password never falls back and never connects.
- **Recovery that worked: bridge through the factory default.** `0x332` over the LAN (old = current, new =
  the factory default): the camera re-keys, the handset's default-password attempt matches and it connects at
  once, then rotates the camera to its own new password and sends it Wi-Fi settings (the camera drops
  off the home Wi-Fi until "Configure Wi-Fi" on the handset). Its "Connect mobile phone" QR (version 1)
  then gave HA the new password through Reconfigure; HA connects enhanced. End state: camera enhanced,
  handset and HA both connected.
- **Raw captures** of the handset and the camera's SoftAP from this run (including the decryptable one
  behind the authKey finding) are kept with the owner's research notes, outside this repo.
