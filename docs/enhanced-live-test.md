# Plan: live test of the opt-in switch to enhanced security

What it checks, on a real camera, in one pass:

1. **The recovery procedure.** Re-pairing an enhanced camera returns it to plain mode. This is the claim
   the user-facing text gives as "expected" (`enhanced-opt-in.md`, "Open points").
2. **The switch run from Home Assistant.** The Repairs offer appears, can be ignored and found again, and
   the fix flow switches the camera, with the handset following on its own.

It needs an RM5754HD on firmware 4.2.5.9 or newer, a parent handset on 4.2.1.2 or newer, and the owner at
the camera and the handset. It starts from an **enhanced** camera, because re-pairing it is the way to plain
mode. The camera is out of service only during the re-pair and the credentials step (steps 2–3).

## Before touching the camera (no downtime)

**0. Install the build.** Copy `custom_components/vtech_baby` into the instance's `custom_components/`,
then restart Home Assistant. The build needs no new `vtech-link`: the installed module stays. If the
integration came from HACS, reinstall it through HACS after the test.

**1. Run the build against the camera as it is (enhanced).**
- The camera connects and its entities are live.
- Repairs has no "enhanced security" offer for it.
- Reconfigure shows no "Switch to enhanced security" option.

## Re-pair to plain (camera out of service)

**2. Re-pair the camera from the handset**, the way it was first set up: the camera's pairing gesture, then
the handset's pairing menu.

**3. Give Home Assistant the new credentials.** It asks for them (reauth). Give it the handset's new pairing
QR. Then read the camera's mode, which Repairs and the diagnostics download both show:

- **Plain:** the offer appears in Repairs, and the entry's `plain` is `true` in the diagnostics. The recovery
  works. Go on.
- **Still enhanced:** no offer, and `plain` is `false`. The camera still works with Home Assistant and the
  handset, because the connect falls back to enhanced. The recovery text is wrong, though, so **stop** and
  record it. A factory reset and a fresh pairing come next.

## Switch to enhanced from Home Assistant

**4. Ignore the offer, then bring it back.** In Repairs, choose Ignore on the offer, then "Show ignored". The
offer is listed there.

**5. Run the fix from Repairs.**
- The intro shows firmware 4.2.5.9 (or the camera's own).
- Choose "a handset on 4.2.1.2 or newer". The handset must be connected.
- Tick the confirmation, and the progress screen follows.
- Expected: the flow finishes within seconds, and the issue is gone.
- With the handset showing live view during the switch, note whether it keeps playing or recovers on its
  own.

**6. Check the result.**
- The diagnostics show `plain: false`.
- The camera's entities are live.
- Reconfigure no longer offers the switch.

**7. Wait five minutes.** Repairs then has no "parent handset hasn't reconnected" issue. A handset power
cycle isn't needed: a 4.2.1.2 handset has been seen to reconnect to an enhanced camera after one.

## Left out, and why

- **The switch from Reconfigure.** It runs the same steps as the Repairs fix, and is covered offline. Step 3
  shows the menu option is there.
- **The failure outcomes** (locked out, no answer, still plain, handset gone). They can't be caused safely on
  a working camera. The offline tests cover each of them.
- **Older camera firmware, and "no handset".** They don't apply to this hardware.

## Risks

- **The re-pair leaves the camera enhanced.** It stays usable, as it was before step 2. This is the step
  that hasn't been run before.
- **Step 5 locks the camera out.** That would need the camera to derive its key from a password other than
  the one Home Assistant just logged in with, so it isn't expected. The recovery is step 2 again, which also
  answers the re-pair question.

## Results

Record each step's outcome here, then update "Open points" in `enhanced-opt-in.md` and the text the
integration shows.

### Run of 2026-12-07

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
