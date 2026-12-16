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
- the night-light (red, orange or yellow; any colour on cameras with a colour night-light) and the status LED;
- night vision, resolution, motion sensitivity, sound detection, notification interval and lullaby timer;
- a speaker for the camera's lullabies, its volume, and text-to-speech or other media;
- a hold-to-talk dashboard card, to talk live through the camera;
- pan and tilt buttons, on cameras that report they pan and tilt (on others they are added disabled: enable them
  to try).

![The camera's device page in Home Assistant](https://raw.githubusercontent.com/Kasoo/vtech_baby/refs/heads/main/images/device.png)

## Known supported devices

| Model | Status | Details |
|---|---|---|
| RM5754HD | Designed for | The integration is developed and tested on it |
| RM5764HD | Reported working | [#2](https://github.com/Kasoo/vtech_baby/issues/2) |
| RM5764V2 | Reported working | [#7](https://github.com/Kasoo/vtech_baby/pull/7) |
| RM7764-2HD | Partly working | [#9](https://github.com/Kasoo/vtech_baby/issues/9) |
| RM7766 | Reported pairing | [#3](https://github.com/Kasoo/vtech_baby/issues/3) |

### Not confirmed yet

Models someone has tried, where we don't know yet whether they work.

| Model | Details |
|---|---|
| RM5766V2 | [#8](https://github.com/Kasoo/vtech_baby/issues/8) |
| VM901C | [#4](https://github.com/Kasoo/vtech_baby/issues/4) |

### Suspected from shared firmware

Nobody has reported these yet, but they ship the **same camera firmware image** as a model above, so they
almost certainly speak the same protocol. Listed as suspected, inferred from the firmware rather than a user
report — a report either way is very welcome.

| Model | Shares firmware with | Note |
|---|---|---|
| RM5756 | RM5766 | same camera image; fixed camera with a colour night-light |
| RM7756 | RM5766 | same camera image; 7-inch model, fixed camera with a colour night-light |

**Tell us how your camera gets on**, whether it works or not. If your model isn't listed, or doesn't work as
listed, [open an issue](https://github.com/Kasoo/vtech_baby/issues/new). If it just works, a pull request
adding it to the table above is welcome.

**NOTE: Only the RM5754HD has been tested by the author.** VTech sells many baby monitors. Although most
are likely built on the same platform, other models are likely to require different communication opcodes
or encryption secrets, and may not work at all, or only partly.

When you add a camera, the integration detects its model, and warns you if it's an untested model
before you choose whether to add it anyway.

[`COMPATIBILITY.md`](COMPATIBILITY.md) walks through
checking a different model against your own camera — classifying its pairing QR, and probing whether it
connects — and what to include in a report. The integration reads both pairing-QR formats seen so far: the
RM5754HD's, and the shorter one some other models (such as the RM5764HD) show. Some QRs list a camera without
its UID and password; the integration says so, and [`CREDENTIALS.md`](CREDENTIALS.md) describes other ways to
get them.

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

**Before you switch**, read the [recovery guide](RECOVERY.md). Turning enhanced mode off, and getting out of
any lockout, takes the camera's pair button, a computer with Wi-Fi (Linux or Windows), and the `vtech-link` tool that
comes with the integration. Keep the parent handset switched off while the camera is in pairing mode.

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
