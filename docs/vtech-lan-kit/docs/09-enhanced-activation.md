# 09 — Enhanced-mode activation

Enhanced and plain modes are specified in `10-transport-session.md` ("Selecting the mode"). This
doc specifies the wire protocol that **converts a camera from plain to enhanced**; no other
mode transition is documented.

There is no IOCtrl that deactivates authKey (enhanced → plain directly). The camera returns to plain
only by re-entering pairing mode and taking a fresh SETPASSWORD, which clears the enhanced flag (§5).
Any client can send it once the owner has put the camera into pairing mode; with the camera's own
password as the new one, nothing else changes.

> **Run on a real camera from a non-parent client.** A plain RM5754HD on firmware 4.2.5.9 answered
> `0x7ef` with `0x7f0` `{int32 = 1}` in well under a second. The §4 verify then connected with the
> authKey derived from the camera's current AV password, and the DTLS AV login succeeded. A 4.2.1.2
> parent handset, power-cycled afterwards, connected to the activated camera on its own (§7). The §5 route back to plain
> (pairing gesture, then SETPASSWORD with the same password) has been run: the camera came back plain
> with its password unchanged, and was activated again afterwards. The §7 recovery of a handset that had
> lost the camera's password has been run once. The mode distinction and connect result codes in §1 have
> been seen live in both modes.

> **Precautions.** Activation is state-changing, and undoing it takes the pairing gesture at the camera as well as the wire (§5). A mismatch
> between the authKey the camera derives and the one the caller expects locks every subsequent client
> out with `-68`; recovery is the §5 route back to plain, which needs the owner at the camera for the
> pairing gesture. Whether any status LED on the
> camera changes during or after activation is not characterised.

## 1. What activation changes

Mode-selection and the connect result codes are specified in `10-transport-session.md`
(§"Selecting the mode", including its "The IOTC connect result code" paragraph). In summary:

Before activation (**plain** camera):
- Keyless `IOTC_Connect_ByUID` succeeds (result 7 — `10-transport-session.md`).
- `IOTC_Connect_ByUIDEx` with any authKey ⇒ **`-69`**
  (`IOTC_ER_DEVICE_NOT_USE_KEY_AUTHENTICATION`), persistent.
- `avClientStartEx` with `security_mode = 0` and AV password `K` ⇒ success.
- `avClientStartEx` with `security_mode = 1` (DTLS) ⇒ refused by the camera; the error is "camera
  does not support DTLS". The specific SDK error code returned for this refusal is **not
  characterised in this kit**.

After activation (**enhanced** camera):
- `IOTC_Connect_ByUIDEx` with the correct authKey ⇒ success (result 1 or 7 —
  `10-transport-session.md`).
- `IOTC_Connect_ByUID` with no authKey, or with the wrong authKey ⇒ **`-68`**
  (`IOTC_ER_DEVICE_REJECT_BY_WRONG_AUTH_KEY`), with no fallback to plain.
- `avClientStartEx` with `security_mode = 1` and AV password `K` ⇒ success.
- `avClientStartEx` with `security_mode = 0` against an enhanced camera: **not characterised**.

The authKey the camera will accept after activation is `base62_8(HKDF-SHA256(salt = MASTER_KEY,
ikm = K))` where `K` is the camera's AV password at the time of activation (`05-provisioning.md`
§authKey derivation). The camera derives its own expected authKey from its current AV password;
clients do not push a key separately. On receipt of `0x7ef` the camera reads its *current* AV
password, runs that same `base62_8(HKDF-SHA256(salt = MASTER_KEY, ·))` construction (the salt is the
same 16 bytes as the client's), registers the result as its IOTC authKey and restarts its IOTC login.
It also enables the DTLS AV-login flag in the same step (see §5). The enhanced state **persists across
reboots**, so the camera stays enhanced without a parent.

## 2. Preconditions

Check all before sending the activation IOCtrl.

1. **The camera is reachable and plain.** A keyless `IOTC_Connect_ByUID` succeeds. (An enhanced
   camera returns `-68` to a keyless connect — `10-transport-session.md`.)
2. **The caller knows `K` and has confirmed it against the camera.** `avClientStartEx` with
   `security_mode = 0`, `account = "admin"`, password `K` must succeed.
3. **`K` is a stable per-camera value**, not a factory default / pending placeholder.
   `05-provisioning.md` §Rotation describes the parent-driven case in which a Wi-Fi change rotates
   `K`; the first-time pairing in `07-wifi-pairing.md` sets `K` deliberately via SETPASSWORD, which
   SETWIFI is not known to change. Activation is only safe once the caller has deliberately set
   `K` and verified it holds.
4. **An escape path is in hand.** If activation succeeds but the camera's derived authKey does not
   match `base62_8(HKDF(MASTER_KEY, K))` — for example because `K` silently rotated between the
   caller's SETPASSWORD and the activation — every client is locked out with `-68`. Recovery is a
   factory reset at the camera. Refuse to proceed without physical access to the camera.
5. **Camera and parent support are established (§7).** The camera is known to support enhanced, and
   either no physical parent handset is in use or the handset is known to tolerate an enhanced camera.
   Activation cannot be probed by trying it (§7), so support must be settled beforehand.

## 3. The activation IOCtrl

Send IOCtrl `0x7ef` (enhanced-mode activation; VTech-private opcode, no published `IOTYPE_` name).

**Request payload** — 20 bytes, all zero:

| Offset | Size | Field | Value |
|---|---|---|---|
| `@0x00` | 20 B | `payload` (meaning not characterised) | `0x00` × 20. |

Await reply `0x7f0`. **Wait up to 5 seconds.** The reply's *arrival* is the success signal — any
`0x7f0` within the timeout means activation was accepted. The body is a 4-byte `{int32 = 1}`, but a
caller should **not** gate success on the value: treat the opcode's arrival as success and ignore the
body (no caller is known to depend on the value). A body other than `1` is not a failure signal.

| Opcode | Body | Semantics |
|---|---|---|
| `0x7f0` | 4 bytes, `int32 = 1` | arrival within 5 s = activation accepted (ignore the value) |

If no `0x7f0` arrives within 5 s, activation is deemed failed. The camera's state at this point is
**not characterised** — treat it as potentially partially-changed and run the §4 verification
before making any further claim.

## 4. Verification

After the activation call, tear down the IOTC session and reconnect with authKey. Because `0x7ef`
restarts the camera's IOTC login, **wait for the camera to come back before verifying** — an
immediate reconnect can return a transient `-13`/timeout that is not lockout. Give it a few seconds,
or until a keyless `IOTC_Connect_ByUID` draws any reply, then verify:

```
authKey = base62_8(HKDF-SHA256(salt = MASTER_KEY, ikm = K))   # 05-provisioning.md
sid = IOTC_Connect_ByUIDEx(uid, sid, {account="admin", authKey=authKey})
```

Decision ladder:

- **`sid ≥ 0`** ⇒ enhanced connect succeeded; activation is complete. Follow up with
  `avClientStartEx` `security_mode = 1`: success ⇒ DTLS is in force.
- **`sid == -68`** ⇒ the camera answered and rejected the key: it accepted activation, but its
  derived authKey ≠ the caller's. This is a definitive reject, not a transient (a camera still
  completing its re-login returns `-13`/timeout, handled below — not `-68`), so do **not** retry the
  key. Every client is now locked out. Recovery is the §5 route: in pairing mode `oldpasswd` is not
  checked, so the SETPASSWORD can set any password the caller chooses, and the camera comes back plain
  with it.
- **`sid == -69`** ⇒ the camera did not activate (it is still plain). Safe outcome, no state
  change on the camera.
- **`sid == -13`** (unreachable) or other transient IOTC error ⇒ **not lockout.** Retry a keyless
  `IOTC_Connect_ByUID` once the transient clears:
  - keyless succeeds ⇒ camera is still plain — treat as "activation failed", no state change.
  - keyless fails with `-68` ⇒ retry the authKey connect `IOTC_Connect_ByUIDEx`. If that then
    succeeds the camera is enhanced; if it still returns `-68`, report locked out.
  - keyless fails with `-13` again ⇒ the camera is unreachable; wait and retry the keyless probe;
    do not claim either "plain" or "enhanced" or "locked out" until a connect of either shape
    completes.

## 5. Notes

- **No deactivation opcode exists.** The `0x7ef` body is 20 zero bytes (no field is read); there is
  no variant with a non-zero body. The way back to plain is a SETPASSWORD while the camera is in pairing
  mode, which clears the enhanced flag (`07-wifi-pairing.md` §4.3). It needs the owner at the camera for
  the pairing gesture, and nothing else:
  1. The owner puts the camera into pairing mode (`07-wifi-pairing.md` §2); it lasts 180 seconds.
  2. Connect without an authKey, on the home LAN or else the camera's SoftAP, and log in as `admin` with
     the factory default password (the only login pairing mode accepts).
  3. Send `0x332` with `newpasswd` = the camera's current password `K` (`oldpasswd` is ignored in pairing
     mode); expect `0x333` result 0.

  The camera is then plain, still on its network, with the same `K`: clients that hold `K` reconnect
  keyless (an authKey connect gets result 6 and falls back). A re-pair from a handset also ends pairing
  mode with a SETPASSWORD, so it returns the camera to plain too, but with a new password. A handset
  can't re-pair a camera it already holds (§7), so the steps above are the general route.
- **`0x7ef` and DTLS.** Activation enables **both** the authKey-gated IOTC connect **and** the DTLS AV
  login (`security_mode = 1`) in one step: the activation handler derives/registers the authKey *and*
  sets the DTLS flag together. Internally they are separate flags, but there is **no wire opcode to
  enable only one**, so a camera that accepts an enhanced connect also accepts the DTLS login.
- **Idempotence.** Repeating `0x7ef` against an already-enhanced camera is **benign**: the camera
  re-derives the authKey from the same current AV password and re-registers the same value (it rotates
  nothing). Still, gate the call behind the §2 plain check and do not re-send after success.
- **Interaction with Wi-Fi changes.** A Wi-Fi change that rotates `K` via SETPASSWORD
  (`05-provisioning.md` §Rotation; `90-ha-runtime.md` error ladder) changes the derived authKey.
  Because SETPASSWORD on an enhanced camera re-derives and re-registers the authKey from the new `K`
  (§1; `07-wifi-pairing.md` §4.3), the camera **stays enhanced** across such a rotation and expects
  the authKey derived from the new `K` — clients must recompute the authKey from the new `K` and
  reconnect. (SETPASSWORD is the only characterised way `K` rotates; see `07-wifi-pairing.md` §6.)

## 6. Tool-shape recommendation

An implementation of this flow should:

1. Default to a **read-only probe** that connects plain, confirms mode, reads device info, and
   reports what it would do — no activation call.
2. Require an **explicit `--apply`** flag (ideally a one-shot confirmation) to run the state-
   changing `0x7ef`.
3. Always run the §4 verify after `--apply` and refuse to claim success without it.
4. Always print the recovery procedure (factory reset at the camera) in the `--apply` summary so
   the owner knows the exit route if the verify shows `-68`.
5. **Print no credentials; mask values from the camera the way the integration's compatibility
   report does** (letters as `A`/`a`, digits as `9`, binary as its length) so the output can be
   pasted into a GitHub issue without leaking the owner's UID, AV password or authKey.

## 7. Camera and parent-unit support

Activation changes the camera for **every** client at once: once enhanced, a keyless or wrong-key
connect is refused with `-68` and there is no automatic fall-back to plain (§1, `10-transport-session.md`).
So before offering activation, establish that both the camera and any physical parent handset will accept
the change.

### Camera support
The activation opcode is **ungated**: a camera that implements it acts on it unconditionally, so you
**cannot** discover support by sending `0x7ef` — a camera that supports it would simply be activated by the
probe. Establish support beforehand instead, from `DEVINFO`; only when the camera's `DEVINFO` reply is
too short to carry the flag, by the owner's word (with neither, do not activate). Every known firmware
sends the full reply, so the owner's word is a fallback that isn't expected to be needed:

- **The camera says so (read over the wire).** `DEVINFO` (`0x330` → `0x331`) byte `@52` bit 0 is set
  exactly when the camera's firmware supports enhanced security (`70-device-info.md`), and `DEVINFO` is
  already the required connect prep, so the answer is in hand before activation with no extra call. The bit
  clear means the firmware has no enhanced mode: don't activate. Support is per firmware build, not per
  version number: the version series differ between models, and a later build of the same model can lack
  it.
- **The camera was enhanced before (owner-attested), only when `DEVINFO` can't say.** Ask
  the owner whether this camera has ever run in enhanced mode — for instance whether its pairing QR carried a
  **type-5** credential as opposed to a type-4 (plain) one (`05-provisioning.md`). Since §2 requires the
  camera to be plain *now*, this means a camera that was enhanced and has since been re-paired to plain.

### Parent-unit support (not directly knowable)
After activation a physical parent handset must also connect with the authKey. A parent reaches an
enhanced camera only when **both** hold:

1. its firmware includes the authKey connect path, and
2. the authKey it derives matches the camera's — i.e. it still holds the same AV password `K` the camera's
   authKey was derived from (`05-provisioning.md`).

If either fails the parent is refused with `-68` (result 5) and, unlike a keyless client, **does not
fall back to plain**.

**How a handset connects.** It keeps up to three stored AV passwords per camera: a pending new one, the
current one and a backup (the one before). On each connect it tries the authKey derived from each in turn
(new, current, backup), then the one derived from the factory default password. Result 6 (`-69`) makes it
retry keyless, with the same passwords in the same order at the AV login. A login never changes the stored
passwords. A handset whose stored passwords no longer include the camera's `K` is refused with result 5
every time and never connects. It keeps searching, but can also hang, sending nothing, until it reboots
itself or is powered off (holding the power button much longer than usual).

**A handset sets the camera's password on its own.** When its login succeeds by the backup or the factory
default password, or while it holds a pending new password, the handset sends `0x332` right after logging
in, with the pending password, or else its current one. On a confirmation (`0x333` result 0) its current
password becomes the backup and the sent one its current. So after a successful connect the camera holds
the handset's current password. Two cases matter:

- **In pairing mode** the handset logs in by the factory default (the only password pairing mode accepts),
  so it always sends `0x332`. A handset in step with the camera sends `K`: the camera leaves pairing mode,
  plain, with `K` unchanged (the §5 route, run by the handset). A handset with a pending password sends
  that instead: the camera leaves pairing mode plain, with a password only the handset holds.
- **A pending password** (which the handset's "Reset Settings" creates) is also sent on an ordinary
  connect, outside pairing mode. The camera then takes the handset's password and keeps its mode, and every
  other client needs the new password.

It can only do so if it can reach the camera: a camera in pairing mode is often off its configured network
(`07-wifi-pairing.md` §2), and a handset on that network then does not end pairing mode.

So keep handsets switched off while a camera is in pairing mode, unless the handset is meant to end it.
`0x342` is not part of a connect: the handset sends its network settings only after it has itself joined a
new network, or from its menus.

**Recovering a handset that holds none of the camera's password.** Power-cycle the handset once the camera
is on the factory default: a running handset may not try it. Set the camera's password to the factory
default with `0x332` (`oldpasswd` = `K`) over a session that knows `K`. An enhanced camera stays enhanced
and re-derives its authKey from the default, which the handset tries, so it connects, and then sends `0x332`
with its pending or current password (above). It may also send its network settings with `0x342`, after
which the camera leaves its network until the handset is given one. Every other client then needs the
handset's password, for example from its pairing QR. Until the handset takes over, the camera is on the
factory default password, so do not leave it there.

**A handset cannot re-pair a camera it already holds, if that is its only camera.** Adding a camera skips
any camera whose SoftAP name matches one it holds, removing a camera is refused while only one is held,
and resetting the handset's settings keeps its cameras (it clears only its own network settings, which
puts it in direct mode, over the camera's SoftAP).

There is **no characterised opcode that reports a connected parent's capability**, and a parent handset
cannot be queried directly — it is a client that dials the camera, not a device that accepts connections.
Parent support therefore has to be judged from the handset itself, not probed over the wire.

One behaviour is worth knowing: a parent may be capable of enhanced yet never activate it on its own — such
a parent runs the camera in plain mode, yet still **connects to** a camera that is already enhanced (it
presents the authKey when the camera requires one). Whether a parent activates enhanced is a **factory
setting** of the parent unit: firmware updates do not change it, so a parent that shipped without it never
activates a camera, however new its firmware. Treat a parent on **4.2.1.2 or newer** as including the authKey
connect path: a 4.2.1.2 handset that never activated a camera itself connected to an activated camera after a
power cycle, and later builds are assumed to keep it (not checked). An older version
is unverified. The owner reads the handset's firmware version on the handset
itself: **Menu → Help → Product Info & Support** shows "Parent Unit Version" (the handset) and "Baby Unit
Version" (the camera, the same value `DEVINFO` returns).

## 8. Offering activation as a user-facing feature

Enhanced mode is worth offering, but undoing it takes the pairing gesture at the camera (§5), and it affects a physical parent handset
if one is in use. Present it plainly, not alarmingly:

- **What it adds.** In plain mode the camera uses no key authentication and no DTLS: a client still needs
  the account and AV password `K` to log in, but the IOTC session opens without a key, and the AV login and
  IOCtrl traffic cross the LAN unencrypted, where another device on the segment can read them. The camera's
  SoftAP is up alongside its network (`07-wifi-pairing.md` §2), and its WPA2 key derives from the BSSID it
  broadcasts (§3 there), so a device within Wi-Fi range can join it, reach the camera and read the plain
  traffic of a client that uses it (a parent handset in direct mode), without being on the LAN. Enhanced adds
  two things — an **authKey gate** on the IOTC connect (a client without the authKey cannot open a session at
  all) and **DTLS** on the AV channel (the login and control traffic are encrypted on the wire). (The
  live-view media encryption is application-level and independent of the AV-channel mode; it is expected to
  carry over to plain but has not been exercised there — `50-media-decryption.md`, `10-transport-session.md`.)
- **The one risk to state.** If the user still uses a **physical parent handset** whose firmware lacks the
  authKey connect path, or that no longer holds the camera's current AV password, enabling enhanced will stop
  that handset connecting until the camera's password matches one it holds (§7). A parent on **4.2.1.2 or newer**
  includes the authKey path (§7); such a handset that still holds the camera's current AV password keeps
  working, including after a power cycle. An older version is unverified — neither
  confirmed to work nor known to fail. If there is no physical handset in use, there is nothing to lock out.
- **Show the recovery first.** Before the user proceeds, give them the way back: the camera's pairing
  gesture, then a pairing-mode SETPASSWORD with the camera's own password (§5), which a client that holds
  `K` can send. Confirm they have physical access to the camera before activating. If a handset stops
  connecting afterwards, the factory-default route in §7 brings it back.
- **Gate the offer.** Activate only when §2 holds and the camera satisfies a §7 support signal — its
  `DEVINFO` reports enhanced support (`@52` bit 0), or, when `DEVINFO` is too short to say, the owner
  confirms it was enhanced before. A clear bit is a "no" that the owner can't override. For the parent, the
  owner confirms **either** that no physical handset is in use **or** that the handset's "Parent Unit Version"
  (Menu → Help → Product Info & Support, §7) is **4.2.1.2 or newer**; any other case is an explicit opt-in to the
  lockout risk. Always behind an explicit confirmation (§6).
