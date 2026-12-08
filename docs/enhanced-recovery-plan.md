# Plan: recovery from enhanced mode inside Home Assistant

Status: **plan**. Part 1 is built; Part 5 is done in its interim form (the text points at the README). It follows `enhanced-opt-in.md` ("The recovery procedure") and the live run in
`enhanced-live-test.md`. The protocol facts are in the kit: `07-wifi-pairing.md` §2 and §4.3, and
`09-enhanced-activation.md` §5 and §7.

## Why

The switch to enhanced is offered in the integration, but its way back is not. Today the integration
tells the user to re-pair the camera from the handset, which a handset with one camera can't do. Both
routes that do work need a client that holds the camera's password, which Home Assistant does. So Home
Assistant can run them, with the owner at the camera for the pairing gesture where one is needed.

## Part 1: don't start reauth for pairing mode (prerequisite, a bug fix)

**Built** (2026-12-08), as below except the Connection sensor attribute: the session raises `PairingMode`,
the manager retries every 15 s and starts reauth after five minutes, and the config flow names pairing
mode. `design-notes.md`, "Known issues", describes it. Not yet seen live.

A camera in pairing mode answers result 6 to an authKey connect and accepts only `admin` / factory
default. The manager falls back to plain, the login is refused, and reauth starts at once
(`design-notes.md`, "Known issues"). Pairing mode ends by itself after 180 seconds.

- On a refused AV login, try one more login: keyless, `admin`, factory default. If it is accepted, the
  camera is in pairing mode (or unprovisioned). Close that session at once, send nothing on it, and
  retry the normal connect with backoff for up to about five minutes before treating the refusal as
  wrong credentials.
- Log it at INFO ("the camera is in pairing mode"), and put it in the Connection sensor's attributes if
  that is cheap.
- Tests: the fake camera gets a pairing-mode state (result 6 to any key, login only with the default,
  back to the stored state after a timer); no reauth while it lasts, and reauth when a wrong password
  outlasts it.

This also gives Part 2 its detector.

## Part 2: Reconfigure → "Return to plain mode"

Shown while the entry is enhanced, beside the credential options.

1. **Explain.** Enhanced mode turns off; the camera's password stays the same; Home Assistant and the
   handset keep working, plain. Switch the handset off first, and leave it off until this finishes.
2. **"Put the camera into pairing mode now"**, with the model's gesture (the RM5754HD: hold the pair
   button while powering it on, until it says "Ready to start pairing"; the light blinks green and
   orange).
3. **Progress step.** The manager drops its session and polls for pairing mode (the Part 1 probe) on
   the home LAN, every couple of seconds, for up to four minutes. When found: on that session, send
   `0x332` {old = anything, new = `K`} and wait for `0x333` result 0.
4. **Check.** Connect keyless with `K` until it works (a few seconds); store `plain = True`. The
   `enhanced_available` offer comes back with the user's earlier "ignore" intact.
5. **Outcomes:** plain (done); pairing mode never seen (abort with what to check, nothing changed); the
   SETPASSWORD refused or unanswered (abort; the camera leaves pairing mode on its own and stays as it
   was).

Locked out (`enhanced_failed`): the same steps fix it, since pairing mode ignores the old password.
The issue's fix flow can run them, with `new` = the entry's password.

**Reachability, still to time live:** the camera stays on its home network in pairing mode (kit 07 §2),
but the gesture is made at power-on, so it is reachable only once it has rejoined, some way into the 180
seconds. (One live run didn't find it on the LAN during pairing mode; the rejoin time may explain it.)
Before building Part 2, make the gesture a few times and time when the NAS first reaches the camera: if
that leaves too little of the 180 seconds, this route needs a client on the camera's SoftAP, a kit tool
(Part 4).

## Part 3: Reconfigure → "Reconnect the parent handset"

For a handset that has stopped connecting while Home Assistant still connects (the handset holds none
of the camera's password, kit 09 §7).

1. **Explain** what happens: the camera is briefly on the factory default password; the handset
   connects and gives the camera a new password of its own; Home Assistant then needs the handset's new
   pairing QR (the handset's "Connect mobile phone"). The handset must be on, near the camera, and set up
   on the home Wi-Fi, or the camera may follow it off the network.
2. **Bridge.** `0x332` {old = `K`, new = factory default}. Store the bridge in the entry (the old `K`, a
   deadline) before sending, so a restart can finish or undo it.
3. **Wait** up to five minutes. The manager connects with the default's authKey and password. The
   handset has taken over when that connect starts failing with `-68` (or the AV login is refused): the
   camera has a new password.
4. **Taken over:** go to the QR step (`update_qr`) in the same flow; the existing QR path stores the new
   password and finds the mode.
5. **Not taken over by the deadline:** `0x332` {old = default, new = `K`}, check, restore the entry,
   abort with what to try (handset on, closer, off USB power, then run this again).
6. A restart mid-bridge: on load, if a bridge is stored and its deadline has passed, try the default; if
   it connects, restore `K`; if it doesn't, the handset has taken over, so start reauth.

**Never leave the camera on the factory default.** It is the one password anyone can guess, and a camera
on it may count itself unprovisioned (kit 07 §4.2). Hence the stored bridge and the timer.

**Unknowns:** what the camera does while on the default (it stayed enhanced and on the network in the
one run, but only for seconds before the handset took over); and whether a handset already on the home
Wi-Fi still sends SETWIFI.

## Part 4: kit tool for when Home Assistant can't reach pairing mode

`vtech-link` CLI, or a kit client script: join the camera's SoftAP, wait for pairing mode, send the
same-password SETPASSWORD. Everything it needs was done by hand on the live run: the SoftAP PSK, the
LAN search on 192.168.71.0/24, the `admin` / default login, `0x332`. It also covers owners with no Home
Assistant.

## Part 5: the text

**Interim version done** (2026-12-08): the strings point at the README's "Enhanced security" section,
which gives both routes by hand (kit 09 §5 and §7, with the `vtech-link` CLI). When Parts 2 and 3 ship,
point the strings at their menu entries instead.

Replace the recovery text in `strings.json` / `translations/en.json`: the intro (`enhanced`), the
confirm step and its checkbox, `enhanced_locked_out`, `enhanced_unknown`, `parent_not_reconnected`.

- **Way back:** "Reconfigure → Return to plain mode, with the camera's pair button" (Part 2), or the kit
  tool (Part 4) until Part 2 ships.
- **A handset that stops connecting:** "Reconfigure → Reconnect the parent handset" (Part 3).
- **The handset advice:** switch it off while the camera is in pairing mode.
- **The checkbox:** "I can reach the camera to press its pair button if I need to" (not "re-pair the
  camera and the handset").
- **`parent_not_reconnected`:** a handset connected straight to the camera's Wi-Fi may not show as
  connected (`enhanced-opt-in.md`, "Open points").

If the strings ship before Parts 2 and 3, point at the kit tool and the README instead of menu entries
that don't exist yet.

## Order

1. Part 1 (bug fix, with tests).
2. The live check that decides Part 2: is the camera reachable on the home LAN in pairing mode?
3. Part 2, or Part 4 if the answer is no; Part 5's text to match.
4. Part 3.

## Live tests needed

- Pairing mode reachable over the LAN: a few gestures, watching from the NAS.
- Part 1: a gesture while Home Assistant runs; no reauth, and the entities come back after the timeout.
- Part 2 end to end, with the handset off, then switched on afterwards (plain).
- Part 3 end to end, with the handset on the home Wi-Fi, and its QR into Reconfigure.
