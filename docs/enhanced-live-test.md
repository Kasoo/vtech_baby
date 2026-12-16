# Plan: live tests before releasing enhanced security

The opt-in switch is on `main` and unreleased. The run of 2026-12-07 (Results, below) showed the switch from
Repairs works, but it switched with "no handset", and its plan's way back to plain (re-pair from the handset)
turned out to be impossible. This plan covers what that run left open, with the `vtech-link` command
(`vtech-link/recovery/`, installed with the Python package) doing the camera-side steps:

- **A.** Pairing mode while Home Assistant runs: no reauth (recovery plan Part 1), and how soon the NAS can
  reach the camera in pairing mode (decides whether Part 2 is worth building). Also the first live run of
  `search` and `probe`.
- **B.** `recover` (route P) on the home network with the handset off, then the handset on a plain camera.
- **C.** The switch with the handset connected, and the five-minute handset check.
- **D.** The handset left on in pairing mode; `recover` over the camera's SoftAP; `bridge` (optional).

**Needs:** the RM5754HD on firmware 4.2.5.9 or newer; the parent handset on 4.2.1.2 or newer, not on USB
power from a PC (it wedges its Wi-Fi at boot); the owner at the camera and the handset throughout; the NAS
instance; a Linux laptop with 2.4 GHz Wi-Fi for D2. The camera's UID and password `K` (Home Assistant's
entry; `docs/vtech-lan-kit/client/vtech_provision.py --env` from the QR prints them).

**Start and end state:** camera enhanced, handset connected, Home Assistant connected. The camera is out of
service only during the pairing-mode windows (about three minutes each).

**The handset rule** (kit 09 §7): a handset that connects while the camera is in pairing mode logs in by the
factory default and sends its own password at once, which ends pairing mode with the camera plain. So it is
off from before each gesture until the camera has left pairing mode, except in D1, which tests exactly that.

## Before touching the camera (no downtime)

**0. Build and install.**
- Wheels: `vtech-link/release.sh` for `x86_64-musl` (the HA container) and `x86_64-glibc` (the laptop),
  from a committed tree.
- NAS: copy `custom_components/vtech_baby` from `main` into the instance's `custom_components/`; install the
  musl wheel in the container (`python3 -m uv pip install <wheel>`, AGENTS.md "Try an unpublished
  vtech-link in HA"); restart Home Assistant. `vtech-link --help` in the container shows the commands. If the
  integration came from HACS, reinstall it through HACS after the test.
- Laptop: `uv venv -p python3 ~/vtl && uv pip install -p ~/vtl <glibc wheel>`, before leaving the home
  network (D2 has no internet).
- In each shell that runs the tool: `export VTECH_PWD=<K>` (or let it ask), and `CAM=<the camera's UID>` (`UID` is read-only in bash).
- Keep a tail of the Home Assistant log for each window, and note the wall-clock time of each gesture.

**1. Baseline.**
- `vtech-link search` (NAS container): lists the camera's UID and address. **First live run** of the
  UID-less search; if it finds nothing, the rest still works (the connects search by UID).
- `vtech-link probe $CAM`: "enhanced, password accepted".
- Home Assistant: entities live, Security mode sensor `enhanced`, Parent unit sensor on, no vtech_baby issue
  in Repairs, Reconfigure shows no switch option. The handset shows live view.

## A. Pairing mode while Home Assistant runs (handset off)

**2. Switch the handset off.** It stays off until step 6.

**3. Gesture, watched.** On the NAS: `vtech-link probe $CAM --watch --wait 300`. Then the pairing gesture
(hold the pair button while powering the camera on, until "Ready to start pairing"; the light blinks green
and orange). The watch prints each change with its time: enhanced → unreachable → pairing mode →
enhanced. It only logs in, which changes nothing.

- **Pass:** Home Assistant logs that the camera is in pairing mode, starts no reauth, and its entities come
  back by themselves once pairing mode ends (180 s after the gesture). The camera is enhanced again.
- **Record:** seconds from the gesture (the watch's "unreachable") to "pairing mode", and to "enhanced".

**4. Repeat step 3 twice** for the timing. If the NAS reaches the camera with at least a minute of pairing
mode left each time, Part 2 (route P from Reconfigure, over the LAN) is viable, and step 5 runs on the NAS.
Otherwise step 5 runs from the laptop on the SoftAP (as D2).

## B. Back to plain with `recover`, handset still off

**5. `vtech-link recover $CAM`** on the NAS (or as D2). It reports the camera enhanced, says to make the
gesture, waits for pairing mode, sends SETPASSWORD with `K`, and checks a keyless login with `K`.

- **Pass:** it ends "Done: the camera is plain". Home Assistant reconnects plain with no reauth, the
  Repairs offer appears, and the Security mode sensor reads `plain`. `vtech-link probe $CAM`: "plain,
  password accepted".

**6. Switch the handset on.** Expected from its firmware: it logs in plain with its current password (`K`)
and sends nothing.

- **Pass:** it connects and shows live view, and keeps it for ten minutes with no freeze. The Parent unit
  sensor reads on. `probe` still says plain with `K`.
- **Fail (not connecting):** it holds none of `K`; recover it with `vtech-link bridge $CAM` (D3's step) and
  record it. If it connects but the camera's password changes (`probe`: "plain, password refused"), it held
  a pending password: give Home Assistant its QR code (route Q).

## C. Switch with the handset connected

**7. Run the fix from Repairs** with the handset showing live view. Choose "a handset on 4.2.1.2 or newer",
tick the confirmation, and note whether the handset's live view keeps playing or recovers on its own.

**8. Check the result.** Diagnostics `plain: false`, entities live, Security mode sensor `enhanced`,
Reconfigure no longer offers the switch, `probe`: "enhanced, password accepted".

**9. Wait five minutes.** No "parent handset hasn't reconnected" issue; the Parent unit sensor reads on.

**10. Power-cycle the handset.** It reconnects by itself and shows live view.

## D. Further tests (backlog for the same session)

**D1. The handset left on in pairing mode** (camera enhanced, handset connected, as after step 10). Run
`probe --watch` on the NAS and make the gesture with the handset on. Expected from its firmware: the
handset logs in by the factory default as soon as the camera answers, and sends `K`; the camera leaves
pairing mode early, plain with `K`.
- **Pass:** the watch goes unreachable → (briefly) pairing mode → plain, well inside 180 s. The handset
  reconnects; Home Assistant reconnects plain with no reauth and raises the offer.
- **If the camera ends on another password** (`probe`: "plain, password refused"; Home Assistant asks for
  credentials): the handset held a pending password. Give Home Assistant the handset's QR code (route Q).
- If it passes, owners with a working handset have a way back to plain without the tool: the gesture with
  the handset on. That goes into `RECOVERY.md`.
- Then switch back to enhanced from Reconfigure (the entry point C doesn't cover), handset connected.

**D2. `recover` over the camera's SoftAP** (the release test "tool over the SoftAP"; handset off). On the
laptop: find the camera's network (`nmcli -f SSID,BSSID,CHAN dev wifi list | grep VTECH`), get its key
with `~/vtl/bin/vtech-link softap-key <BSSID>`, join it, then `vtech-link search --ip 192.168.71.1` and
`vtech-link recover $CAM --ip 192.168.71.1`. Pass as step 5. Rejoin the home network; handset on; switch
back to enhanced from Repairs.

**D3. `bridge`** (optional; it ends with the handset's password in Home Assistant through its QR). Make a
stranded handset on purpose:
1. Handset off. Change the camera's password from our side: the dev CLI's `ioctrl` with `0x332`
   {old = `K`, new = `K2`} (`VTECH_IOCTRL_HEX`), then give Home Assistant `K2` (Reconfigure, typed).
2. Handset on: it holds `K` and older ones, so it gets "wrong key" and never connects. `probe` with `K2`
   still says enhanced, accepted.
3. `VTECH_PWD=K2 vtech-link bridge $CAM`, handset near the camera. Expected: the handset logs in by the
   factory default and sends its current password, `K`; the tool reports the takeover.
4. Home Assistant then asks for credentials: the handset's QR code (or `K`, typed). If the camera leaves
   the home Wi-Fi, "Configure Wi-Fi" on the handset.
- Also run `bridge` once with the handset off, to see it put `K2` back after its wait (`--wait 60`).

## Left out, and why

- **The failure outcomes of the switch** (locked out, no answer, still plain, handset gone). They can't be
  caused safely on a working camera. The offline tests cover each of them.
- **The reset gesture (route X).** It deletes the camera's recordings and settings; run it separately, with
  the owner's say.
- **The bridge from Home Assistant (Part 3).** Not built; D3 runs it by hand.

## Risks

- **The handset is stranded** (step 6 or 10): `vtech-link bridge`. If the camera then leaves the home Wi-Fi,
  "Configure Wi-Fi" on the handset brings it back.
- **The camera locks out** at step 7: `vtech-link recover`, over the SoftAP if need be.
- **`recover` misses the window:** pairing mode ends with no change; run it again and make the gesture again.
- **A `bridge` stopped before it put the password back** (the dev CLI stopped mid-wait, a `kill -9`, or the
  camera unreachable; the Python command restores on Ctrl-C, SIGTERM and SIGHUP): `probe` then says
  "enhanced, on the factory default password"; run `vtech-link bridge $CAM --restore` once it answers.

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

### Run of 2026-12-16

Integration from `f328724` on the NAS with the released `vtech-link` 0.4.0 in HA; the tool from the new wheel,
run from a desktop on the camera's LAN.

- **Step 1: pass.** `search` found the camera from the HA container and the desktop; `probe`: enhanced,
  password accepted. No Repairs issue, Reconfigure offers only QR or typed password.
- **Steps 3–4: HA passes, pairing mode not reachable over the LAN.** Two gestures (button held with the camera
  running; button held at power-on). Both times the camera was on neither the router nor the second access point
  until pairing mode ended. The second time a watch over its SoftAP showed pairing mode for about 180 s. HA
  lost the camera, reconnected by itself after the window and started no reauth. HA never saw pairing mode, so
  its handling of it is still not seen live. Step 5 runs over the SoftAP (as D2).
- **Found:** the Reconfigure title shows a formatting error (missing `name`), logged again every few seconds
  while the dialog is open; `probe --watch` prints "unexpected answer: link closed: RemoteClose" at the moment
  pairing mode ends.
- **Step 5: pass.** `recover` over the SoftAP saw pairing mode and set the password; HA reconnected plain with no
  reauth and raised the Repairs offer. First live run of `recover`.
- **Step 6: pass.** The handset connected to the plain camera about 25 s after booting and streamed for ten
  minutes; the password was unchanged.
- **Steps 7-9: pass.** Switched from Repairs with the handset streaming. The handset showed "establishing a secure
  connection" for about a minute, then recovered by itself. No "handset hasn't reconnected" issue.
- **Step 10: pass, with a network delay.** After a power cycle the handset searched for about five minutes with no
  reply. Cause, reproduced: it moved from the second access point to the router while that access point, which
  the camera was on, still held its station entry, so the camera's replies went to the dead link. Removing the
  entry connected it within a second. Its searches carried the right UID and the current key. Not a camera,
  handset or integration fault.
- **D1: fail (route H not usable).** Gesture with the camera running and the handset on and streaming. The stream
  hung at once and the handset tried to reconnect; the camera was off the home network, in pairing mode on its
  SoftAP only, for the full 180 s, then came back enhanced with the same password. The handset and HA
  reconnected by themselves.
- **D3: pass, after a handset reboot.** With the handset off, the camera's password was changed to a throwaway one
  (dev CLI, `0x332`). The handset then tried its current, one older and the factory default key, never the new
  one, hung without searching, and rebooted by itself after a few minutes to the same effect. `bridge` set the
  factory default; the running handset did not try it (its login polls read "Silent"). A forced power cycle
  (button held about 30 s) let it take over within about a minute. It sent its current password, so the camera
  ended on the original one, enhanced, on the same Wi-Fi. Right after the takeover the handset hung once more;
  an ordinary power cycle fixed it (cause unknown).
- **Plain mode (open since 0.4.0): pass.** Live view (video and audio, reopened, no noticeable delay) and
  talk-back (hold-to-talk and `tts.speak`) on the plain camera. Talk-back starts 1-2 s late and can lose the end.
- **Switch from Repairs with the handset streaming, and from Reconfigure: pass**, the handset reconnecting by
  itself each time. The success message now tells the owner to give it time.
