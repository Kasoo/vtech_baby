# VTech Baby Monitor for Home Assistant

An **unofficial** Home Assistant integration for **VTech RM-series** baby monitor cameras. It talks to the
camera directly over your local network: no VTech account, and no cloud. It is developed and tested on the
RM5754HD, and other models are reported to work (see [Supported models](#supported-models)).

It is not developed, endorsed or supported by VTech or ThroughTek, and is not affiliated with either.
VTech, ThroughTek, TUTK, Kalay and the product names here are trademarks of their owners, and are used
only to identify compatibility.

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

## Supported models

The integration talks directly to the baby unit (camera), however we require the pairing QR from the parent
unit so support for both is currently required. VTech's RM-series comes in two generations, each with its
own app. Many models exist in both, with the same number on the box: the app your guide tells you to install says which you have. Several models share the same
camera firmware, so a result on one often carries across to the others.

The features and the app are from VTech's quick start guides where we have one; a night-light of "none" means
the guide doesn't mention one. Most of these models haven't been tried, so
**if you have one, please [tell us](#other-models) how it goes**, working or not.

**Outlook:** ✅ works · 🟡 likely / partial · 🔵 _(model)_ same camera firmware as that model · ⚪ unknown.
**?** marks a guess from the model number.

### Generation 1: *MyVTech Baby Pro* app

| Model (variants) | Set | Night-light | Baby unit (camera) | Parent unit | Outlook | Tested |
|---|---|---|---|---|---|---|
| **RM5754HD** | 5″ · fixed | 3 colours | RM5754 · v4.2.5.9 | RM5754 (5″) | ✅ works | author |
| **RM5764HD** | 5″ · pan-tilt | none | RM5764 · v4.2.5.9 | RM5754 (5″) | ✅ works | user [#2] |
| **RM7754HD** | 7″ · fixed | unknown | unknown | RM7754 (7″) | 🟡 likely | — |
| **RM7764HD** (-2HD) | 7″ · pan-tilt | none | unknown | RM7754 (7″) | ✅ works | user [#9] ¹ |
| **RM5756HD** | 5″ · fixed | colour | RM5766 · v2.2.4.9 ² | RM5766 (5″) | 🔵 (RM5766) | — |
| **RM5766HD** (-2HD) | 5″ · pan-tilt | colour | RM5766 · v2.2.4.9 ² | RM5766 (5″) | 🟡 likely | — |
| **RM7756HD** (-2HD) | 7″ · fixed | colour | RM5766 · v2.2.4.9 ² | RM7766 (7″) | 🔵 (RM5766) | — |
| **RM7766HD** (-2HD) | 7″ · pan-tilt | colour | unknown | RM7766 (7″) | 🟡 likely: pairs | user [#3] ¹ |
| **RM7767HD** | 7″ · pan-tilt | 3 colours | unknown | unknown | ⚪ unknown | — |
| **RM7768HD** | 7″ touch screen · pan-tilt | colour | unknown | unknown | ⚪ unknown | — |
| **RM2751** | 2.8″ · fixed | 10 colours | unknown | unknown | ⚪ unknown | — |

### Generation 2: *MyVTech Baby Plus* app

These may be sold as "Gen 2", "V2" or "HDV2".

| Model (variants) | Set | Night-light | Baby unit (camera) | Parent unit | Outlook | Tested |
|---|---|---|---|---|---|---|
| **RM5754HD** Gen 2 | 5″ · fixed | colour | unknown | unknown | 🟡 likely | — |
| **RM5755HD** Gen 2 | 5″ · fixed | colour | unknown | unknown | 🟡 likely | — |
| **RM5756HD** Gen 2 | 5″ · fixed | colour | unknown | unknown | 🟡 likely | — |
| **RM5764HD** Gen 2 (-2HD) | 5″ · pan-tilt | none | RM5764V2 · v2.1.1.7 | unknown | ✅ works | user [#7] |
| **RM5766HD** Gen 2 (-2HD) | 5″ · pan-tilt | colour | RM5766V2 · v2.1.3.4, v2.0.3.9 | unknown | 🟡 works on v2.1.3.4, login fails on v2.0.3.9 ³ | users [#8] |
| **RM7754HD** Gen 2 | 7″ · fixed ? | unknown | unknown | unknown | ⚪ unknown | — |
| **RM7764HD** Gen 2 | 7″ · pan-tilt ? | none ? | unknown | unknown | 🟡 likely | — |
| **RM7766HD** Gen 2 (-2HD) | 7″ · pan-tilt | colour | unknown | unknown | 🟡 likely | — |
| **RM4761** | 3.5″ · pan-tilt | colour | unknown | unknown | ⚪ unknown | — |
| **RM6767HD** | 5.5″ · pan-tilt | colour | unknown | unknown | ⚪ unknown | — |
| **RM7787** | 7″ · fixed, over the cot | colour | unknown | unknown | ⚪ unknown | — |
| **RM9752** | camera only · fixed | none | unknown | none | ⚪ unknown | — |
| **RM9761** | camera only · pan-tilt | colour | unknown | none | ⚪ unknown | — |

### VM-series

Not investigated yet.

| Model (variants) | Set | Baby unit (camera) | Parent unit | Outlook | Tested |
|---|---|---|---|---|---|
| **VM901** (HD / -2HD / VM901C) | 5″ · pan-tilt | unknown | VM901 (5″) | ⚪ unknown | user [#4] |
| **VM928HD** (-2HD) | pan-tilt | unknown | VM928 | ⚪ unknown | — |

¹ The report doesn't say which generation, so it may belong to the other table.

² We haven't confirmed which generation this firmware is for.

³ One owner reports enhanced mode, live video and audio, and temperature working on camera firmware 2.1.3.4;
talk-back and pan/tilt are untested. Another owner, on 2.0.3.9, can't log in yet and we don't know why. The
pairing QRs seen so far carry no credentials: see [CREDENTIALS.md](CREDENTIALS.md).

[#2]: https://github.com/Kasoo/vtech_baby/issues/2
[#3]: https://github.com/Kasoo/vtech_baby/issues/3
[#4]: https://github.com/Kasoo/vtech_baby/issues/4
[#7]: https://github.com/Kasoo/vtech_baby/pull/7
[#8]: https://github.com/Kasoo/vtech_baby/issues/8
[#9]: https://github.com/Kasoo/vtech_baby/issues/9

**What the model numbers encode.** In most RM numbers the **first** digit is the parent screen (5 = 5″, 7 = 7″)
and the **third** is the camera (5 = fixed, 6 = pan-tilt). So an RM**5**7**6**4 is a 5″ pan-tilt set and its 7″
twin is the RM**7**7**6**4. The number doesn't say which generation or app a set belongs to.

Other VTech models may use different commands or secrets, and may work only partly or not at all. When you
add a camera whose model isn't reported to work, the integration warns you before you choose whether to add it.
See [Other models](#other-models) to try yours and report how it went.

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

If the QR doesn't work for you, or lists the camera without its UID and password (some models' QRs do), you
can type the UID and password instead. If your cameras are in the MyVTech Baby Pro app, a separate helper
can read those from your VTech account: see [`CREDENTIALS.md`](CREDENTIALS.md) (it adds a trusted device to
the account).

The camera's credentials may change when its Wi-Fi settings change or when the "Update security key"
option is used. Home Assistant then can't connect, and asks you to re-pair the camera: it shows
**Authentication expired for** *camera name* in **Settings → Repairs**, and the integration has a
**Reconfigure** button in **Settings → Devices & services**, which you can also use at any time. Select it,
scan the camera's current QR code on the parent unit, and paste the text in, or type the new password.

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

## Enhanced security

A camera in plain mode accepts a connection from any device on your network that knows its UID, and the
login and commands cross the network unencrypted. In enhanced mode the camera checks a key before it accepts
a connection, and encrypts the login and commands. For a camera in plain mode on supported firmware,
**Settings → Repairs** offers the switch. It applies to every client, the parent handset included. It has
been tried only on the RM5754HD so far.

**Before you switch**, read the [recovery guide](RECOVERY.md). Turning enhanced mode off, and getting out of
any lockout, takes the camera's pair button, a computer with Wi-Fi (Linux or Windows), and the `vtech-link`
tool that comes with the integration. Keep the parent handset switched off while the camera is in pairing mode.

## Other models

If your model isn't listed, try adding it. If it doesn't pair or connect, [`COMPATIBILITY.md`](COMPATIBILITY.md)
shows how to find out how far it gets, using its pairing QR, and what to put in a report.

Tell us how it goes, whether it works or not: [open an issue](https://github.com/Kasoo/vtech_baby/issues/new),
or if it just works, send a pull request adding it to the table above.

## Notes

- The integration only talks to the camera over the local network, and never contacts any internet
  servers. Home Assistant itself needs internet access to install `vtech-link` from PyPI, the first time
  and whenever its container is recreated.
- While the parent unit is on, video quality is limited to 720p.
