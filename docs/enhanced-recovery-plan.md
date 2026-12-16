# Plan: recovery from enhanced mode

Status: **done**. Part 1 is built; Part 4 (the emergency tool) is built as the `vtech-link` command and run live
(2026-12-16); Part 5, the recovery guide, is written (`RECOVERY.md`). **Parts 2 and 3 will not be built** (owner
decision 2026-12-16): the live tests showed that recovery always needs a client on the camera's own SoftAP, since
the camera is often off the home network in pairing mode, so it stays with the tool and out of Home Assistant.
They are kept below as the record of what was considered. It follows `enhanced-opt-in.md` ("The recovery procedure") and the live run in
`enhanced-live-test.md`. The protocol facts are in the kit: `07-wifi-pairing.md` §2 and §4.3, and
`09-enhanced-activation.md` §5 and §7.

## Why

The switch to enhanced is offered in the integration, but its way back is not. Today the integration
tells the user to re-pair the camera from the handset, which a handset with one camera can't do. Both
routes that do work need a client that holds the camera's password, which Home Assistant does. So Home
Assistant can run them, with the owner at the camera for the pairing gesture where one is needed.

## Scenarios and the routes out of each

Every way a camera, the handset or Home Assistant can end up stuck, with the routes that recover it.
The aim is that no scenario leaves an owner locked out of their own camera.

### Recovery routes

| Route | What it does | Needs | Run live | Usable by an owner today |
|---|---|---|---|---|
| **P**: pairing-mode reset | Pair button, then a keyless login as `admin` / factory default and `0x332` with a password of the owner's choice. The camera is plain with that password (kit 09 §5). With the camera's own password nothing else changes. | The owner at the camera; a client that reaches it within the 180 s, on the home LAN or the camera's SoftAP; a tool. | Yes, over the SoftAP (2026-12-07), by hand | Once released: `vtech-link recover` (Part 4) |
| **H**: handset in pairing mode | A handset in step with the camera, on during pairing mode, logs in by the factory default and sends its own password, `K`: route P with no tool (kit 09 §7). A handset with a pending password sends that instead (then route Q for Home Assistant). | A handset that connects. | No (firmware reading; live test D1) | Yes, if D1 confirms it |
| **Q**: handset QR | The handset's "Connect mobile phone" QR carries the camera's current password; Reconfigure takes it. | A handset that connects. | Yes (2026-12-07) | Yes (Reconfigure) |
| **B**: bridge | `0x332` to the factory default; the handset connects with it and sends the camera its own password; then route Q (kit 09 §7). | A client that holds the password (Home Assistant), the handset on and near the camera. | Once, by hand | `vtech-link bridge`, once released |
| **D**: default login | A camera on the factory default needs no pairing mode: any client logs in and sets a password (kit 07 §2). | A client on the LAN or SoftAP. | Yes | No: a tool |
| **F**: handset Wi-Fi | The handset's "Configure Wi-Fi" puts the camera back on the home network. | A handset that connects. | Yes (2026-12-07) | Yes (on the handset) |
| **W**: wait | Pairing mode ends after 180 s with no change (kit 07 §2). | Nothing. | Yes | Yes |
| **X**: reset gesture | A longer hold returns the camera to plain and resets its settings and recordings (kit 07 §2). Whether it keeps the password and the home network, and how long to hold, are not known. | The owner at the camera. | No | Unknown |

### Scenarios

| # | Scenario | How it arises | Who still connects | Routes out | Covered for an owner today |
|---|---|---|---|---|---|
| 1 | Owner wants plain again | Their choice | Everyone | P with the same password | No (P needs the CLI) |
| 2 | Locked out after the switch (`-68`) | The camera keyed to a password other than Home Assistant's. Not expected: the switch goes out on a session that just logged in with it. | Maybe the handset, if it holds the camera's password | Q if the handset connects (no pair button); else P, then row 4 for the handset | Partly (Q) |
| 3 | Switch outcome unknown | No reply, camera unreachable | Settles to plain, enhanced or row 2 | The connect fallbacks decide; then as that row | Yes |
| 4 | Handset stranded | The camera's password was changed by another client (another handset, a tool, route P with a new password), so the handset holds none of it. How the handset got here on 2026-12-07 is not fully reconstructed. | Home Assistant | B, then Q; F if the camera leaves the home Wi-Fi. P does not help: the handset still holds no matching password. | Once released (`bridge`) |
| 5 | Handset too old for enhanced | Owner took the "older handset" risk | Home Assistant | P with the same password; the handset then connects plain | No (P) |
| 6 | Home Assistant lost the password | Entry deleted, old backup, reinstall | The handset | Q | Yes |
| 7 | Nobody holds the password | Row 6 with no working handset (no handset at all, or row 4 or 5) | Nobody | P with a new password, then add the camera with typed credentials (its UID from LAN search) | No (P) |
| 8 | Pairing mode while Home Assistant runs | The gesture, deliberate or not | Nobody for 180 s | W (Part 1 keeps Home Assistant from asking for credentials). A handset that is on ends it early, plain (route H); with a pending password, then Q. | Yes, once Part 1 is seen live |
| 9 | The handset changes the password | A Wi-Fi change from the handset | The handset | Q (Home Assistant asks for credentials) | Yes |
| 10 | Bridge left on the factory default | Home Assistant stopped mid-bridge, or the handset never took over | Anyone who knows the default | `bridge` restores the password on timeout or a signal; if it was killed first, D. An exposure, not a lockout. | Once released (`bridge`) |
| 11 | Camera off the home Wi-Fi | The handset sent its own Wi-Fi settings (after B), or the network changed | Clients on its SoftAP | F. Without a working handset there is no confirmed route: SETWIFI from any other client is not characterised (kit 07). The same holds in plain mode. | Only with a handset |
| 12 | Reset gesture | Deliberate or accidental long hold | Unknown | If it keeps the password and network: everyone reconnects plain. If not: row 7 or 11. | Unknown |

### What this shows

- **Route P is the floor.** Every lockout ends in P, and P needs only the pair button and a client that can
  reach the camera. The protocol guarantees an owner with physical access a way back, whatever state the
  camera is in. What is missing is a way to run P that an owner can use: today it means building the CLI.
- **P is safe to publish.** It works only within 180 s of the pair button, so it gives nobody without
  physical access anything new.
- **The hard cases are without a handset:** rows 5 and 7 need P, and row 11 has no route at all. Row 4 is
  the only scenario that needs B, which leaves the camera on a public password for up to five minutes and can
  take it off the home Wi-Fi. A handset that is connected holds the camera's password (it sends its own
  password on any login it makes other than with its current one), so the switch with the handset connected
  keeps it in step; B is for a handset whose camera was given a password by someone else.
- **Route H is not usable (live, 2026-12-16).** The camera was off the home network for the whole pairing
  window, so the handset left on could not end it. The guide must not offer it.
- **Route X is untested.** If the reset gesture keeps the password and the network, it is a way out with no
  tool at all, at the cost of the camera's settings and recordings.

### Proposed order (Part 4 is a release blocker, owner decision 2026-12-12)

1. The emergency tool for route P (Part 4) and the recovery guide (Part 5), shipped with the release that
   offers the switch. The tool covers rows 1, 2, 5 and 7 even when Home Assistant is gone.
2. Part 1 seen live. (The LAN-reachability check was to decide Part 2; it came out against, and Parts 2 and 3
   are not to be built: see Status.)
3. Characterise the reset gesture (route X) when the owner accepts losing the camera's settings.

## Part 1: don't start reauth for pairing mode (prerequisite, a bug fix)

**Built** (2026-12-08), as below except the Connection sensor attribute: the session raises `PairingMode`,
the manager retries every 15 s and starts reauth after five minutes, and the config flow names pairing
mode. `design-notes.md`, "Known issues", describes it. Still not seen live: in the runs of 2026-12-16 Home
Assistant never reached the camera while it was in pairing mode (it lost it and reconnected, with no reauth).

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

**Not to be built** (owner decision 2026-12-16; see Status and "Reachability" below). Route P is `vtech-link
recover` over the SoftAP.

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

**Reachability (live, 2026-12-16): Part 2 over the LAN is not viable.** In two gestures, one with the camera
running and one at power-on, it joined no access point until pairing mode ended, while its SoftAP showed pairing
mode. It was reached over the LAN in pairing mode once (2026-12-07). Route P needs a client on the SoftAP, the
kit tool (Part 4).

## Part 3: Reconfigure → "Reconnect the parent handset"

**Not to be built** (owner decision 2026-12-16): recovery stays with the tool (see Status). Route B is `vtech-link
bridge`, which keeps the default-password window short and restores the password itself.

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

## Part 4: the emergency tool (release blocker)

**Built** (2026-12-16) as the `vtech-link` command (`vtech-link/recovery/`, crate `vtech-link-recovery`), not
yet run against the camera (`enhanced-live-test.md`, B and D2). It ships in the PyPI package as a console
script (`_vtech_link:main`), and the development CLI runs the same code. Commands: `search` (the UID-less LAN
search), `probe` (which mode, from logins only; `--watch` timestamps each change), `recover` (route P, as
below), `bridge` (route B, with a timer and Ctrl-C that put the password back; `--restore`), `softap-key`
(the SoftAP's WPA2 key from its BSSID). The flows are tested offline against a model of the camera and the
handset (`recovery/src/fake.rs`), and `probe` over the real link against the simulator.

**A release blocker** (owner decision, 2026-12-12): the release that offers the switch also ships a way to
run route P that an owner can use without building anything. It covers rows 1, 2, 5 and 7 of the scenario
table, including an owner whose Home Assistant is gone.

What it does:

- **Find the camera** by LAN search, on the home network or the camera's SoftAP (192.168.71.0/24). On the
  SoftAP it also gives the Wi-Fi name and password to join, from the BSSID (kit 07 §3).
- **Wait for pairing mode**, telling the owner to make the gesture, and act within the 180 s.
- **Set the password:** keyless connect, `admin` / factory default, `0x332`, `0x333` result 0, then a keyless
  connect with the new password to show the camera is plain. By default the new password is the camera's own
  (nothing else changes); the owner can choose a new one when nobody knows the old one (row 7).
- **Print what to give Home Assistant** (Reconfigure, typed credentials), and nothing secret unless asked.
- **Send nothing else.** It never sends SETWIFI, never activates enhanced, and does nothing outside pairing
  mode.

Everything it needs was done by hand on the live run of 2026-12-07.

### How it reaches owners: decide before building

What exists today:

- **The Python module** (`vtech-link` on PyPI): Linux only (x86_64 and aarch64, glibc and musl), and Python
  3.13 or newer (`abi3-py313`). Debian 12 and Raspberry Pi OS (bookworm) ship 3.11, Ubuntu 24.04 ships 3.12;
  `uv` can fetch a 3.13 to run it (`uvx`), still on Linux only.
- **The `vtech-link` CLI** (`vtech-link/cli`, Rust): not distributed; built from source.
- The Rust core has no OS-specific code, so macOS and Windows builds are likely to work, but none has been
  tried.

Options:

1. **A CLI subcommand (`vtech-link recover`), as single-file binaries** on the GitHub release: Linux
   (x86_64, aarch64, static musl), Windows, macOS. No Python. Cross-building a Rust binary is simpler than
   wheels for every platform, and the computer an owner has to hand is usually a Windows or Mac laptop.
2. **A kit Python script on the PyPI module.** Least new build work, but Linux with Python 3.13 only; that
   rules out most laptops and the stock Raspberry Pi OS.
3. **From Home Assistant only** (Part 2). No second computer, but only when Home Assistant still runs and
   reaches the camera in pairing mode over the LAN (live test A). Not enough alone: it misses rows where
   Home Assistant is gone and the SoftAP case.

**Decided** (owner, 2026-12-16): option 2, the console script in the PyPI package, which Home Assistant
already installs: an owner whose Home Assistant runs uses it from the HA container with nothing to download,
and anyone else runs `uvx vtech-link`. Option 1's downloads would come with unsigned-binary warnings on
Windows and macOS. Its limits: Linux with Python 3.13 or newer (`uvx` fetches one), so the SoftAP case needs
a Linux laptop. Wheels for macOS and Windows (lowering `abi3-py313`) would lift that, if owners need it.
Option 3 is out: Part 2 is not to be built.

**Widened** (owner, 2026-12-16): a Windows x86_64 wheel, cross-compiled from Linux with maturin's built-in
cargo-xwin (`release.sh`, set `x86_64-windows`), offered on a best-endeavours basis: built in CI, never run. No
macOS wheel (GitLab's hosted macOS runners need a paid tier); `RECOVERY.md` tells Mac owners they may build from
the sdist with rustup and uv, unsupported. The code compiles for `x86_64-pc-windows-msvc` and both Apple targets
(`cargo check` and clippy, 2026-12-16).

## Part 5: the recovery guide, linked from the switch

**Done** (2026-12-16): `RECOVERY.md`, with `RECOVERY_URL` and every string pointing at it. As planned, except: route
P runs over the camera's SoftAP only (the home network is not reliable in pairing mode); route H is listed under
"What doesn't work"; `bridge` tells the owner to power-cycle the handset; the platforms are Linux, and Windows untested (Part 4).

A user-facing `RECOVERY.md` at the repo root, beside `CREDENTIALS.md` and `COMPATIBILITY.md`. `RECOVERY_URL`
(`const.py`, now the README's "Enhanced security" section) points at it, so every screen of the switch and
every failure issue links straight to it. The README's section shrinks to a summary and a link.

It is written for an owner who is stuck, so it starts from their situation, not from the protocol:

1. **Before you switch:** what to have ready: the camera's password noted down (Home Assistant has it; the
   tool can restore it, and the handset keeps working only if it does), physical access to the camera's
   pair button and power, and a computer that can run the emergency tool.
2. **Which situation are you in?** The scenario table in plain words, each row ending in the steps to
   follow: wants plain again; nothing connects; the handset stopped connecting; Home Assistant lost the
   password; nobody has the password; the camera left the home Wi-Fi.
3. **The routes**, each with its prerequisites stated up front:

   | Route | You need |
   |---|---|
   | Emergency tool, home network | The camera's pair button and power; a computer on the same network as the camera, able to run the tool (platforms as decided above); the camera's password, or a new one to give it |
   | Emergency tool, camera's Wi-Fi | As above, but a computer with 2.4 GHz Wi-Fi, near the camera, that can join a WPA2 network; the tool installed beforehand, since joining the camera's Wi-Fi drops the internet |
   | Handset QR | A handset that connects; Home Assistant's Reconfigure |
   | Handset "Configure Wi-Fi" | A handset that connects |

4. **What doesn't work**, so nobody tries it: re-pairing a camera that is the handset's only one, and
   "Reset Settings" on the handset (it keeps its cameras).
5. **The handset rule:** keep it switched off while the camera is in pairing mode.

Strings to repoint at it: the intro (`enhanced`), the confirm step and its checkbox ("I can reach the camera
to press its pair button, and have a computer that can run the emergency tool"), `enhanced_locked_out`,
`enhanced_unknown`, `parent_not_reconnected`.

## Order

Superseded by "Proposed order" above, now that Part 4 is a release blocker; kept for the history.

1. Part 1 (bug fix, with tests).
2. The live check that decides Part 2: is the camera reachable on the home LAN in pairing mode?
3. Part 2, or Part 4 if the answer is no; Part 5's text to match.
4. Part 3.

## Live tests needed

- Pairing mode reachable over the LAN: a few gestures, watching from the NAS.
- Part 1: a gesture while Home Assistant runs; no reauth, and the entities come back after the timeout.
- The emergency tool: once on the home network, once over the camera's SoftAP, from each platform it ships for
  that is to hand.
