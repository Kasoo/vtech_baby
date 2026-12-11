# VTech Baby Monitor for Home Assistant

An **unofficial** Home Assistant integration for the **VTech RM5754HD** baby monitor camera.
It is not developed, endorsed or supported by VTech or ThroughTek, and is not affiliated with either.
VTech, ThroughTek, TUTK, Kalay and the product names here are trademarks of their owners, and are used
only to identify compatibility.

This integration communicates with the camera directly over your local network, with no VTech account
required and no cloud communication.

You get one device per camera with:

- live video;
- motion and sound alerts, as events and as binary sensors;
- the room temperature, and the too-hot/too-cold alert with its limits;
- the night-light (red, orange or yellow) and the status LED;
- night vision, resolution, motion sensitivity, sound detection, notification interval and lullaby timer;
- a speaker for the camera's lullabies, its volume, and text-to-speech or other media;
- a hold-to-talk dashboard card, to talk live through the camera;
- pan and tilt buttons, on the RM5764 family (on other models they are added disabled: enable them to try).

![The camera's device page in Home Assistant](https://raw.githubusercontent.com/Kasoo/vtech_baby/refs/heads/main/images/device.png)

## Known supported devices

| Model | Status |
|---|---|
| RM5754HD | **Designed for**: the integration is developed and tested on it. |
| RM5764V2 | **Reported working** by a user, including pan and tilt. |

**NOTE: Only the RM5754HD has been tested by the author.** VTech sells many baby monitors. Although most
are likely built on the same platform, other models are likely to require different communication opcodes
or encryption secrets, and may not work at all, or only partly.

When you add a camera, the integration detects its model, and warns you if it's an untested model
before you choose whether to add it anyway.

If you try another model, please report how it went. [`COMPATIBILITY.md`](COMPATIBILITY.md) walks through
checking a different model against your own camera — classifying its pairing QR, and probing whether it
connects — and what to include in a report. Both pairing-QR formats seen so far are supported: the
RM5754HD's, and the shorter one some other models (such as the RM5764HD) show.

## What you need

- The camera already set up with its parent unit, on the same network broadcast domain as Home
  Assistant.
- Home Assistant running on x86_64 or arm64 Linux: Home Assistant OS or Container (musl), or another
  Linux install with glibc 2.17 or later.

The integration has its own implementation of the camera's network protocol (ThroughTek's Kalay),
[`vtech-link`](https://pypi.org/project/vtech-link/), with builds for each of those. Home Assistant
installs it from PyPI by itself.

## Install

With [HACS](https://hacs.xyz): add this repository as a custom repository (type **Integration**),
install **VTech Baby Monitor**, and restart Home Assistant.

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Kasoo&repository=vtech_baby&category=integration)

By hand: copy `custom_components/vtech_baby` into your Home Assistant `config/custom_components/` and
restart.

## Add a camera

1. Add the **VTech Baby Monitor** integration, and choose **Paste the pairing QR text**.
2. On the parent unit, open the camera's **Connect Mobile Phone** QR code. Scan it with any QR reader
   on your phone and paste the text into the setup dialogue.
3. If the parent unit has several cameras, its QR code may hold them all: choose the camera to add. To
   add the next one, add the integration again with the same QR code.

If the QR doesn't work for you, you can type the camera's UID and password instead. If your cameras are in
the MyVTech Baby Pro app, a separate helper can read those from your VTech account: see
[`CREDENTIALS.md`](CREDENTIALS.md) (it adds a trusted device to the account).

The camera's credentials may change when its Wi-Fi settings change or when the "Update security key"
option is used. Home Assistant then can't connect, and asks you to re-pair the camera: it shows
**Authentication expired for** *camera name* in **Settings → Repairs**, and the integration has a
**Reconfigure** button in **Settings → Devices & services**, which you can also use at any time. Select it,
scan the camera's current QR code on the parent unit, and paste the text in, or type the new password.

## Enhanced security

A camera in plain mode accepts a connection from any device on your network that knows its UID, and the
login and commands cross the network unencrypted. In enhanced mode the camera checks a key before it accepts
a connection, and encrypts the login and commands. For a camera in plain mode on supported firmware, **Settings
→ Repairs** offers the switch. It applies to every client, the parent handset included.

**Pairing mode.** On the RM5754HD, holding the pair button while you power the camera on, until it says
"Ready to start pairing" (the light blinks green and orange), puts it in pairing mode for about three
minutes. In pairing mode it refuses its own password and takes only the factory default. Home Assistant
waits for it to end, then reconnects. Keep the parent handset switched off while the camera is in pairing
mode: a handset that connects then can lose the camera's password.

**Undoing it.** Home Assistant can't do this yet. Nothing turns enhanced mode off over the network, but the
camera returns to plain mode, keeping its password, when a client sends it that password while it is in
pairing mode:

1. Switch the parent handset off.
2. Put the camera in pairing mode.
3. Within the three minutes, connect without a key, log in as `admin` with the factory default password
   (`FACTORY_AV_PASSWORD` in [`vtech_provision.py`](docs/vtech-lan-kit/client/vtech_provision.py)), and send
   SETPASSWORD (`0x332`) with the camera's current password as the new one. Do it from a computer on your
   network, or, if the camera has left it, on the camera's own Wi-Fi. The steps and the payload are in the
   protocol kit ([enhanced activation §5](docs/vtech-lan-kit/docs/09-enhanced-activation.md),
   [Wi-Fi pairing §3 and §4.3](docs/vtech-lan-kit/docs/07-wifi-pairing.md)). The `ioctrl` command of the
   `vtech-link` command-line tool can send it; it is built from source (`vtech-link/cli`).
4. Switch the handset back on. It and Home Assistant reconnect in plain mode.

If the camera refuses Home Assistant's key after the switch, the same steps with any new password recover it:
then give Home Assistant that password (**Reconfigure**, type the password).

**If the parent handset stops connecting** while Home Assistant still connects, a handset can't re-pair the
camera: it refuses to re-add a camera it already holds, and won't remove its only one. Instead, set the
camera's password to the factory default (SETPASSWORD from its current password), with the handset on. The
handset then connects and gives the camera a new password of its own, and Wi-Fi settings: if it has none
(it connects straight to the camera), the camera leaves your network until you use the handset's Wi-Fi
setup. Home Assistant then asks for the new credentials: scan the handset's QR code as above. Don't leave
the camera on the factory default if the handset doesn't take over: set its password back
([protocol kit, enhanced activation §7](docs/vtech-lan-kit/docs/09-enhanced-activation.md)).

## Hold to talk

Add a **Manual** card to a dashboard:

```yaml
type: custom:vtech-talk-card
entity: media_player.<camera>_speaker
camera: camera.<camera>_live_view
```

With `camera`, the card shows the live video above the button. It starts muted; the speaker button on the
video turns the camera's sound on. The video keeps its shape while it loads; for a camera that isn't 16:9,
set `aspect_ratio` (for example `4:3`).

Hold the button and talk: your voice streams to the camera as you speak, and stops when you release
it. A lullaby that was playing stops, then restarts afterwards. The browser asks for the microphone the
first time, and the microphone needs Home Assistant over HTTPS. Any user who can control the speaker can
use it.

## Notes

- The integration only talks to the camera over the local network, and never contacts any internet
  servers. Home Assistant itself needs internet access to install `vtech-link` from PyPI, the first time
  and whenever its container is recreated.
- While the parent unit is on, video quality is limited to 720p.
