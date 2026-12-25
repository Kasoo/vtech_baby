# Getting a camera's credentials

The integration needs two things per camera: its **UID** (20 letters and digits) and its **AV password**.
There are three ways to give them, in order of preference.

## 1. The pairing QR (recommended)

On the parent unit, open the camera's **Connect Mobile Phone** QR code, scan it with any QR reader on your
phone, and paste the text into the setup dialogue (**Paste the pairing QR text**). Everything comes from
the QR, with no account and no internet. A QR that holds several cameras offers a choice of camera.

## 2. Typed UID and password

Choose **Type the camera's UID and password** when you add the camera, or later from the integration's
**Reconfigure** (or the re-pair prompt). The integration works out the camera's security mode itself.
Use this when you have the credentials from somewhere else, such as the helper below.

## 3. From your VTech cloud account (helper tool)

If the QR doesn't work for you and your cameras are set up in the **MyVTech Baby Pro** app, the helper
[`tools/vtech_cloud_credentials_pro.py`](tools/vtech_cloud_credentials_pro.py) logs in to your VTech account, reads
its list of cameras, and prints each one's UID and AV password. Then add the camera with option 2.

```
python3 tools/vtech_cloud_credentials_pro.py --email you@example.com
```

It needs Python 3.10 or later and nothing else. Run it on any computer; it doesn't need to be on the
camera's network. It asks for your account password (or reads `VTECH_PASSWORD`), and writes nothing to
disk. `--format env` or `--format json` changes the output; `--trace` shows each request with the secrets
hidden.

**Before you use it**, know what it does to your account:

- **It adds a trusted device to your VTech account.** The first time, VTech emails you a verification code
  (two-factor sign-in), and the helper asks for it. After that the helper is one of your account's trusted
  devices, named `creds-helper`. Run it from a terminal the first time, so it can ask for the code.
- **The trusted device is tied to this computer.** The helper works out its device id from this computer's
  own machine id and your email, and stores nothing. Later runs on the same computer don't need a code;
  another computer, or a reinstall, asks for one again and adds another trusted device. Nobody can work out
  the id from your email alone, so the code still protects your account against someone who only has your
  password. If the computer has no machine id, the helper says so and asks for a code on every run.
- It sends your email and password to VTech's servers, as the app does, and nowhere else.
- It changes nothing else on the account, and nothing on the cameras.
- It relies on how the app talks to VTech's cloud today; a change on VTech's side can break it.
- The integration itself never uses the cloud. This helper is a separate tool you run once, by hand.

The cloud doesn't say which security mode a camera uses; the integration finds out when it connects. If a
camera's credentials change later (a Wi-Fi change or "Update security key"), run the helper again and use
**Reconfigure**.

### MyVTech Baby Plus (RM5766V2) — fetches the device list; you pick out the credentials

If your cameras are set up in the **MyVTech Baby Plus** app (RM5766V2), that is a different cloud.
[`tools/vtech_cloud_credentials_plus.py`](tools/vtech_cloud_credentials_plus.py) runs the **full
authenticated flow**: it signs in, completes the emailed verification
code if your account asks for one, registers a key so it can sign requests, and fetches your device list.
We only partly know what a camera's record looks like, so it prints a report of the device list instead of
finished credentials. **What we know so far, from two RM5766V2 owners:**

- `data.uid` is the camera's UID.
- `data.pid` is the AV password on one camera (firmware 2.1.3.4), where it is 30 characters long. On another
  (firmware 2.0.3.9) it has a different length and the camera did not accept the login. We don't know why yet.

So try `data.uid` and `data.pid` with option 2, and please
[tell us](https://github.com/Kasoo/vtech_baby/issues/8) your camera's firmware version, the length of
`data.pid` and whether it worked. Never post the values themselves.

```
python3 tools/vtech_cloud_credentials_plus.py --region eu --email you@example.com
```

It prints a **masked report** of the device list — field names, lengths and A/a/9 shapes only, no values —
which is safe to paste when asking for help. `--reveal-secrets` additionally prints the raw device data and
the generated RSA private key. You need that option to read the values of `data.uid` and `data.pid`, but
**that output contains secrets and must not be shared.**

- **It registers a signing key for this computer, separate from the app's.** This is how the tool signs its
  requests. The key is stored per device (keyed by the id this helper identifies as, see below), which is
  distinct from your phone's, so registering does **not** overwrite the app's key or interrupt a signed-in
  handset. Run it only on your own account. Pass `--no-register` to skip it (sign-in + 2FA only; it then
  stops before `oauth/token`, which only answers a signed request).
- **Two-factor sign-in.** With two-step verification on, the Plus cloud emails a 6-digit code **the first
  time** this computer signs in (until its device id is trusted) and the helper asks for it — so run it from a
  terminal the first time, or set `VTECH_CODE` to the code once you have it. Once this computer is trusted,
  later runs skip the code; with two-step verification off there is never a code. The password comes from
  `VTECH_PASSWORD` or a prompt (never a command-line argument).
- **Trusted-device id.** Like the Pro helper, the id this helper identifies as
  (`x-mobile-notification-id`, a 16-hex value) is derived from this computer's machine id and your email
  (an HMAC; the email alone can't produce it, and nothing is stored). So repeat runs on the same computer
  reuse one trusted-device entry rather than adding a new one each time, and once trusted a later run
  skips the emailed code. Set `VTECH_NOTIFICATION_ID` to pin a fixed id of your own; if the computer has no
  machine id, a one-off random id is used each run (so a code is asked each time).

Protocol and the open questions about the device record: `docs/vtech-lan-kit/docs/06-cloud-credentials-plus.md`.
