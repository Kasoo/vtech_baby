# Recovering a camera in enhanced security mode

Enhanced security can't be turned off over the network. The way back to plain mode, and out of every
lockout, goes through the camera's **pairing mode**, which takes you at the camera to press its pair button.
This guide starts from the situation you are in.

The commands below belong to the `vtech-link` tool, which comes with the integration ([The tool](#the-tool)).
On the RM5754HD, **pairing mode** starts when you hold the pair button until the camera says "Ready to start
pairing" (the light blinks green and orange). You can do this with the camera running, or while you power it
on. It lasts three minutes. In pairing mode the camera refuses its own password and usually leaves your Wi-Fi;
it then answers only on its own Wi-Fi network.

## Before you switch

- **The camera's password.** Home Assistant has it (see [Finding the camera's password](#finding-the-cameras-password)).
  Note it down: the way back to plain gives the camera this password again, and the parent handset keeps
  working only if the camera has it.
- **Physical access** to the camera's pair button and power.
- **A computer with 2.4 GHz Wi-Fi** that can run the tool, with the tool installed beforehand: Linux (a laptop or
  a Raspberry Pi), or Windows (not tried yet). On a Mac you build the tool yourself ([The tool](#the-tool)).
  Joining the camera's Wi-Fi drops the computer's internet.

## Which situation are you in?

| Situation | What to do |
|---|---|
| You want plain mode again | [Return to plain mode](#return-to-plain-mode) |
| Nothing connects since the switch (Home Assistant reports the camera refuses its key) | [Return to plain mode](#return-to-plain-mode), with the password Home Assistant has. If the camera refuses it, use a new password. |
| The parent handset stopped connecting, Home Assistant still connects | [Reconnect the handset](#reconnect-the-handset) |
| The handset is too old for enhanced mode | [Return to plain mode](#return-to-plain-mode) |
| Home Assistant lost the password (entry deleted, old backup), the handset still connects | [The handset's QR code](#the-handsets-qr-code) |
| Nobody knows the password | [Return to plain mode](#return-to-plain-mode) with a new password, then add the camera with that password. Then, if you have a handset, [reconnect it](#reconnect-the-handset). |
| The camera left your Wi-Fi | On the handset: **Configure Wi-Fi**. Without a working handset there is no known way. |
| Home Assistant asks for credentials while the camera is in pairing mode | Wait: it reconnects by itself once pairing mode ends. |

## Return to plain mode

The tool puts the camera in plain mode with the password you give it. Given the camera's own password,
nothing else changes, and Home Assistant and the handset reconnect by themselves. Run it from the camera's own
Wi-Fi: in pairing mode the camera is rarely reachable on your home network.

1. **Switch the parent handset off**, and leave it off until the end. A handset that connects while the camera
   is in pairing mode sets a password of its own. If it has hung, [switch it fully off](#if-the-handset-hangs).
   If it no longer has the camera's password, it doesn't connect afterwards either:
   [reconnect it](#reconnect-the-handset) once the camera is plain.
2. **Find the camera's Wi-Fi**, near the camera. Its name looks like `VTECH_xxxx_xxxx`. You need its BSSID
   (six pairs of hex digits) from a Wi-Fi scan:
   - Linux: `nmcli -f SSID,BSSID,CHAN dev wifi list | grep VTECH`
   - Windows: `netsh wlan show networks mode=bssid`, the `BSSID 1` line under the camera's network
   - Mac: see [The tool](#on-a-mac)
3. **Its password** comes from that BSSID:
   ```
   vtech-link softap-key <BSSID>
   ```
4. **Join it** (this drops the computer's internet). On Linux:
   `nmcli dev wifi connect <VTECH_xxxx_xxxx> password <key>`. On Windows or a Mac, pick it in the Wi-Fi menu and
   type the key.
5. **Find the camera's UID** (the camera is at 192.168.71.1 on its own Wi-Fi):
   ```
   vtech-link search --ip 192.168.71.1
   ```
6. **Start the tool**, then put the camera into pairing mode when it says so. Do it with the camera running:
   if you power-cycle the camera, its Wi-Fi goes away and the computer has to join it again.
   ```
   vtech-link recover <UID> --ip 192.168.71.1
   ```
   It asks for the camera's password twice (or reads it from `VTECH_PWD`), checks that the camera accepts it,
   and waits up to five minutes for pairing mode. Then it sets the password and checks it. It ends with
   "Done: the camera is plain".
7. **Rejoin your home Wi-Fi.** The camera returns to it within a minute or two, and Home Assistant reconnects
   in plain mode. Repairs offers enhanced security again; ignore it if you want plain.
8. **Switch the handset on.** It connects in about half a minute.

**If the camera refuses the password** (the tool says so and changes nothing), it has some other password.
Run `recover` with `--new-password` and choose one. Then give Home Assistant the new password (the
integration's **Reconfigure**, **Type the camera's AV password**). A handset doesn't have this password, so it
stops connecting: [reconnect it](#reconnect-the-handset) afterwards. VTech's app doesn't have it either: once the
handset is reconnected, add the camera to the app again from the handset's QR code.

If pairing mode ends before the tool sees it, nothing changes: run it again and make the gesture again.

## Reconnect the handset

This works for a handset that no longer has the camera's password, while Home Assistant still connects.
The tool sets the camera's password to the factory default for a few minutes. Every handset tries that
password last, so the handset connects with it and gives the camera its own password. This runs on your home
network, from any computer on it, Home Assistant's included.

**Expect to re-pair afterwards.** The camera ends up with the handset's password, which is usually not the one
Home Assistant has. Home Assistant then needs that password, or the handset's QR code, through **Reconfigure**.
If you also use VTech's app, add the camera to it again from the handset's QR code.

1. Put the handset near the camera.
2. Run:
   ```
   vtech-link bridge <UID>
   ```
   It asks for the camera's password, the one Home Assistant has.
3. When it says so, **power-cycle the handset**: switch it off and on again. If it has hung, it only switches
   off when you hold its power button for about 30 seconds ([If the handset hangs](#if-the-handset-hangs)).
   A handset that keeps running may not try the factory default; one that has just started does, within about
   a minute.
4. The tool reports the takeover. The camera now has the handset's password, so Home Assistant asks for new
   credentials. The handset usually sends a password the camera had before: if you know one, try it first,
   typed in **Reconfigure**. Otherwise give Home Assistant [the handset's QR code](#the-handsets-qr-code).
5. If the handset doesn't show the picture within a minute or two of the takeover, power-cycle it again: it has
   been seen to hang once more at this point.
6. If the camera left your Wi-Fi, use **Configure Wi-Fi** on the handset.

If no handset takes over within five minutes, the tool puts the password back. Ctrl-C does the same. If the tool was
stopped some other way, the camera may still be on the factory default: run `vtech-link bridge <UID>
--restore` with the same password.

## If the handset hangs

When the handset and the camera no longer share a password, the handset can't connect, and it has
occasionally been seen to hang. Then it goes silent: no picture, no "can't connect" beep, and its power button
seems to do nothing. It may reboot by itself after some minutes, and then hang again.

To switch it fully off, hold its power button for about 30 seconds until it restarts. Then, while it starts up
and before it tries to connect, hold the power button again to switch it off. Leave it off until your steps
say to switch it on: at the end of [Return to plain mode](#return-to-plain-mode), or when the tool says so in
[Reconnect the handset](#reconnect-the-handset). Returning the camera to plain mode doesn't give the handset
the camera's password: only reconnecting it does.

If the handset has trouble connecting in general, try it on battery: some power supplies seem to upset its
Wi-Fi.

## The handset's QR code

On a handset that connects: **Menu**, **Connect mobile phone**. Scan the QR code with any QR reader, and paste the
text into the integration's **Reconfigure** (**Paste the current pairing QR text**). Home Assistant takes the camera's
current password from it and finds the mode itself.

## What doesn't work

- **Leaving the handset on during pairing mode** doesn't return the camera to plain mode: the camera is off
  your Wi-Fi, so the handset can't reach it. Keep the handset off whenever the camera is in pairing mode.
- **Re-pairing the camera from the handset.** The handset won't add a camera it already has, and won't remove
  its only one.
- **The handset's "Reset Settings".** It keeps its cameras, clears its own Wi-Fi settings, and can leave it
  with a password the camera doesn't have.
- **`recover` over your home network.** It works only if the camera stays on your Wi-Fi in pairing mode, and it
  rarely does.

## The tool

`vtech-link` is a command-line tool, installed with the Python package that the integration uses, and needs
Python 3.13 or newer. It sends nothing except what each command says, and it only changes the camera's
password in `recover` and `bridge`. Install it before you need it: joining the camera's Wi-Fi drops the
computer's internet.

### On Linux

Ready-built for x86_64 and 64-bit ARM. Install [uv](https://docs.astral.sh/uv/), then `uv tool install
vtech-link`. uv fetches a suitable Python if the computer has none.

### On Windows

Ready-built for 64-bit Windows on Intel or AMD, but **not tried yet**: please report how it goes. Install
[uv](https://docs.astral.sh/uv/) (for example `winget install astral-sh.uv`), then, in a new terminal,
`uv tool install vtech-link`. If Windows Firewall asks whether to allow Python, allow it. On the camera's Wi-Fi,
always add `--ip 192.168.71.1`.

### On a Mac

There is no ready-built package for macOS, and the tool has never been run on one. You can build it from the
source package, at your own risk: install Rust with [rustup](https://rustup.rs) and
[uv](https://docs.astral.sh/uv/), then `uv tool install vtech-link`, which compiles it (a few minutes; it
downloads the source of its Rust dependencies). If that fails, you are on your own; we can't test or support it.
Two things to know:

- Recent macOS hides Wi-Fi BSSIDs from most apps. If you can't see the camera network's BSSID, read it with a
  Wi-Fi scanner app on a phone, or from another computer.
- macOS may ask whether your terminal may find devices on the local network: allow it.

### In Home Assistant's container

For the commands that run on your home network (`search`, `probe`, `bridge`):
`docker exec -it homeassistant vtech-link --help` (use your container's name, or `podman`). In Home Assistant
OS, the Advanced SSH & Web Terminal add-on with protection mode off gives the same `docker exec`.

### The commands

| Command | What it does |
|---|---|
| `vtech-link search` | Lists the cameras that answer, with their UIDs and addresses |
| `vtech-link probe <UID>` | Says which mode the camera is in, by logging in only. `--watch` repeats it every 2 s and prints each change |
| `vtech-link recover <UID>` | Returns the camera to plain mode through pairing mode. `--new-password` when nobody knows the current one |
| `vtech-link bridge <UID>` | Lets a handset that stopped connecting take the camera over. `--restore` puts the password back |
| `vtech-link softap-key <BSSID>` | The password of the camera's own Wi-Fi |

On the camera's own Wi-Fi, add `--ip 192.168.71.1`. The camera's password is read from `VTECH_PWD`, or
asked for.

## Finding the camera's password

- **From Home Assistant:** it is in `/config/.storage/core.config_entries`, in this camera's `vtech_baby` entry,
  under `av_password`.
- **From the handset:** its QR code (above) carries it. The protocol kit's
  [`vtech_provision.py`](docs/vtech-lan-kit/client/vtech_provision.py) `--qr <text> --env` prints it as
  `VTECH_PWD`.
- **From your VTech account:** [`CREDENTIALS.md`](CREDENTIALS.md), option 3.
