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
