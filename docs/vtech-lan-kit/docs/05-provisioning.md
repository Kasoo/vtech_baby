# 05 — Credential provisioning from the pairing QR

The per-camera credentials needed to connect (`00-prerequisites.md`) can all be recovered offline from
one thing the owner physically has: the parent unit's **"Camera Pairing QR Code"** (its "Connect Mobile
Phone" code).

- The **UID** and **AV password** are encoded in the QR.
- The **authKey** is *derived* from the AV password by a fixed construction. The AV password itself is
  never sent on the wire in enhanced mode; the authKey is sent at each connect (`10-transport-session.md`).

Everything the derivation needs beyond the QR is **app-wide static**: the same for every camera of this
family, and non-rotating. Those values are embedded in the reference implementation, so a user supplies
**only their own pairing QR**.

> **What this means for an integration.** A configuration flow asks the user to scan / photograph the
> pairing QR and derives the full credential set from it, with no cloud account. Re-scanning a freshly rotated QR re-provisions — see *Rotation*, below.

The reference implementation of everything here is `../client/vtech_provision.py` (pure-Python crypto;
reading a QR out of a photo additionally needs `pyzbar` or `opencv-python`).

## App-wide constants

| Constant | Size | Role | In the reference client |
|---|---|---|---|
| QR AES-128 key, VT | 16 bytes | decrypts a camera pairing QR | `QR_AES_KEY_VT` |
| QR AES-128 key, LF | 16 bytes | decrypts an LF-variant pairing QR | `QR_AES_KEY_LF` |
| QR AES-128 IV (VT and LF) | 16 bytes | IV for the VT and LF keys | `QR_AES_IV` |
| QR AES-128 key, version 3 | 16 bytes | decrypts a version-3 pairing QR | `QR_V3_KEY` |
| QR AES-128 IV, version 3 | 16 bytes | IV for the version-3 key | `QR_V3_IV` |
| authKey HKDF salt (master key) | 16 bytes | salts the authKey HKDF | `HKDF_MASTER_KEY` |

They are the same for every camera and do not rotate. The pairing-QR key depends on the QR version and
on one of two device types, VT and LF: a version-3 QR uses the version-3 key and IV; every other version
uses the VT key or the LF key, both under the same IV. The QR does not say which device type it is, so a
decoder tries both keys. The values are in `../client/vtech_provision.py`.

## Pairing-QR format

The QR encodes an ASCII **base64** string. Decoded:

```
[ ver : 1 ][ plaintext_len : 2 big-endian ][ AES-128-CBC ciphertext : N ]
```

- `ver` is `0x05` for this format.
- The ciphertext is **AES-128-CBC, no padding** (length is a multiple of 16), under the pairing-QR key + IV
  chosen as described under the table above. `plaintext_len` is the declared length of the decrypted content.

The decrypted plaintext is a sequence of **TLV** records, each:

```
<camera-index:1>  <type:1>  <len:1>  <value:len>
```

The record's **leading byte is a camera index** (not a constant), and records are grouped by it, so a version-5
QR can carry **several cameras**. The types that appear:

| Type | Field |
|---|---|
| `2` | device name (e.g. `VTECH_5754_xxxx`) |
| `3` | **UID** (the Kalay device identifier, `VTECH_UID`) |
| `4` | **AV password**, for a **plain**-mode camera (no authKey) |
| `5` | **AV password**, for an **enhanced**-mode camera (authKey + DTLS) |
| `7` | MAC address (6 bytes) |
| `8` | model name (a string, e.g. `RM5764V2`). The RM5754HD's QR has none. Not a credential: a camera with a UID and an AV password is provisioned whatever its model |
| `6` | device identifier (the 24-byte VTech ID); not part of the credential set |
| `1` | ignored |

The UID (type 3) and the AV password (type 4 or 5) are the credentials carried by the QR.

**A QR can list a camera without its credentials, or omit it.** A camera's UID and AV password are normally
carried in the QR. They are withheld for a camera only after the parent unit has joined a home Wi-Fi router:
from then, that camera's credentials stay out of the QR until the camera has been set up on that router from
the parent unit (other events, such as the parent unit finding the camera on the network again, may also
restore them). A fresh or direct-only camera whose parent unit has never joined a router still carries its
credentials. A withheld camera may be **absent from the QR entirely**, or **listed by model name alone**
(type 8, no UID or AV password); which of the two a given parent unit does is not established — so a camera
paired to the unit may not appear in its QR at all, and a client should not assume the QR lists every camera.
Completing the parent unit's camera-to-router setup for such a camera is expected to restore its credentials
to the QR, but this has not been confirmed: an RM5766V2 set (parent firmware 3.1.1.3) still withheld them after
Wi-Fi setup, though whether that setup was done from the parent unit is not known. Until then, such a camera can't be provisioned from the QR: its UID answers a LAN search
(`10-transport-session.md`), and its AV password has to come from elsewhere, such as the owner's VTech account
(`06-cloud-credentials-pro.md`, `06-cloud-credentials-plus.md`). A client should provision the cameras that do
carry credentials and say which ones it couldn't.

**A type repeated under one camera index** has not been seen. A client should not merge the two values: it
can't tell which camera each belongs to.

**The credential type encodes the per-camera security mode.** A password under **type 5** means the camera is
enhanced (connect with the derived authKey, DTLS AV login); a password under **type 4** means it is plain
(connect with no authKey, plain AV login). A version-1 QR carries no type and reads as plain.

**The tag is a hint, not the camera's mode.** It records whether the handset that issued the QR switched the
camera to enhanced itself, not the camera's current mode. A camera switched to enhanced some other way (by
a client sending `0x7ef`, `09-enhanced-activation.md`) is still listed under type 4, or in a version-1 QR,
by a handset that never switches cameras itself. The password is the camera's AV password either way. So
connect in the mode the QR suggests, and on refusal try the other mode with the same password
(`10-transport-session.md`):
- **`-69`** to an authKey connect: the camera is plain. Connect with no authKey.
- **`-68`** to a keyless connect: the camera is enhanced. Connect with
  `authKey = base62_8(HKDF(MASTER_KEY, K))` and a DTLS AV login.
- **`-68`** to an authKey connect: a wrong `K`. The other mode won't help; get current credentials.

## Other QR formats

The format above (version byte `0x05`) is the one this specification provisions from, and the one the
RM5754HD emits. Other models in the family emit other formats under the same base64 + AES-128-CBC
envelope (with the keys in "App-wide constants"), differing in the header and the payload shape:

- **Version `0x01`** — base64 decodes to a 2-byte header `[0x01][plaintext_len:1]` followed by the
  AES-128-CBC ciphertext, which uses the **same VT and LF keys as the version-5 QR** (a decoder tries both). To decode:
  base64-decode, read `plaintext_len` from byte 1, AES-128-CBC-decrypt from byte 2 to the end, and keep the
  first `plaintext_len` bytes (the plaintext is NUL-padded up to the AES block boundary). The result is
  **ASCII, comma-separated**, four fields per camera and one or more cameras per code:
  `idx,name,uid,token[,idx,name,uid,token …]` (so the field count is a multiple of 4). The per-camera `name`
  contains `VTECH_`, the `uid` is the 20-character Kalay identifier, and the 8-character `token` has the same
  character set and length as the version-5 AV password. The role of the `token` depends on the camera's
  security mode (`10-transport-session.md`):
  - On a **plain** camera, the `token` **is the AV password**. Such a camera is fully provisionable offline
    from the QR alone: UID (field 3) plus AV password (field 4), account `admin`, and **no authKey** (plain
    mode uses none). Connect per `10-transport-session.md`'s plain path. Each time the camera's security key
    is regenerated, a new QR is issued and the previous `token` stops working.
  - A camera in a version-1 QR **can be in enhanced mode** (see "The tag is a hint" above). The `token` is
    still its AV password: derive the authKey from it and connect enhanced when a keyless connect is refused
    with `-68`.
  Multiple cameras: a version-1 QR holds one or more 4-field records (field count a multiple of 4), each with
  its own UID. The leading `idx` field's meaning
  is **unknown** — a single-camera QR has carried `idx = 1` regardless of the camera's slot on the parent — so a
  client should match cameras by `uid`, not by `idx`. Whether regenerating the security key rotates the token of
  every camera in the QR or only one is **unknown**. The pairing device offers the QR two ways: showing it for a
  phone to scan does **not** change the token, while an explicit "update/regenerate security key" action issues a
  new QR and invalidates the previous token.

- **Version `0x05` from the RM5766V2**: decrypts with the VT key and lists the parent unit's cameras (indexes
  0 and 1 for two cameras), each with only a type-8 record (the model name) and no UID or AV password. Whether
  an RM5766V2 parent unit ever puts the credentials in its QR is unknown.

- **Versions `0x02`, `0x03` and `0x04`** have not been seen from a camera. They are expected to be
  `[ver][plaintext_len:2 big-endian][AES-128-CBC]`, version 3 under the version-3 key and IV, versions 2 and 4
  under the VT or LF key, with an ASCII plaintext of records separated by `|`, each five comma-separated fields:
  device name, UID, a credential, a device identifier and a MAC. Version 3 is expected to mark an enhanced
  camera. None of this is confirmed; the integration recognises these versions and reports them, but does not
  provision from them. The reference client's `--inspect` lists their records, and `--untested` prints a
  record's UID and credential field as candidate credentials, for testing on the owner's camera.

- **Other version bytes** have not been characterised. The envelope is likely the same; the header and
  payload shape are unknown until one is seen.

The authKey derivation below is **not** format-specific: it is a function of the AV password alone, so for
any model whose AV password can be obtained, the authKey is derived the same way.

The reference client's `inspect_qr()` / `vtech_provision.py --inspect` classifies a QR by version byte
without assuming version 5, and recovers the UID from a version-1 QR.

## authKey derivation

The IOTC authKey is computed on the client from the AV password and the app-wide master key:

```
OKM     = HKDF-SHA256( salt = HKDF_MASTER_KEY, IKM = AV_password )      # RFC 5869, 8 bytes used
authKey = concat( BASE62[ OKM[i] % 62 ]  for i in 0..7 )               # 8 base62 characters
```

- **HKDF-SHA256** (RFC 5869): Extract `PRK = HMAC-SHA256(salt = HKDF_MASTER_KEY, IKM = AV_password)`,
  then Expand `OKM = HMAC-SHA256(PRK, 0x01)` (empty `info`); the first **8** bytes are used.
- **base62** over `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz`; each of the 8 bytes
  is reduced `% 62` and mapped through the alphabet, giving an **8-character** authKey.

The authKey is therefore a deterministic function of `(master key, AV password)`. It is passed to
`IOTC_Connect_ByUIDEx` as specified in `10-transport-session.md`, which sends it in the connect probe on
each connection attempt. The master key is app-wide and static, and the derivation discards all but 8
base62 characters of the HKDF output: the mapping from a given AV password to its authKey is fixed and
one-way. It is not, however, a secret barrier: the master key is public and the AV password space is small
(8 characters), so anyone who observes an authKey can recover the AV password by an offline search, and from
it the DTLS PSK. The DTLS PSK of enhanced mode is a separate derivation of the same
AV password (`SHA-256(AV password)`, `10-transport-session.md`); the two share only their input.

## Putting it together

```
qr_text  = base64 payload of the pairing QR         (scanned or read from a photo)
fields   = decode_pairing_qr(qr_text)               # -> uid, av_password, name, mac
authKey  = derive_authkey(fields.av_password)
=> VTECH_UID = fields.uid
   VTECH_PWD = fields.av_password
   VTECH_AUTHKEY = authKey
   VTECH_ACCOUNT = "admin"      (fixed for the RM series)
```

That is the full input set for `00-prerequisites.md` (minus the SDK license, which is app-wide and
handled separately there).

## Rotation / self-heal

The **UID is stable**. The **AV password rotates** on a Wi-Fi change or an "update security key"
re-pair driven by an already-paired client, and because the authKey is a deterministic HKDF of the
AV password it co-rotates. The rotation is a `0x332 SETPASSWORD` the already-paired client sends (with
a newly generated key) alongside the Wi-Fi change; the `0x342 SETWIFI` opcode is not known to change
the AV password itself (`07-wifi-pairing.md` §4.4), and whether the camera ever changes `K` by itself
is not confirmed. For a first-time pairing where the caller runs SETPASSWORD(K) + SETWIFI explicitly
(`07-wifi-pairing.md`), `K` is the value the caller set and SETWIFI is not expected to change it;
because that exchange has not been run end-to-end, implementations should still verify `K` after the
handoff rather than assume it. A stale AV
password/authKey makes the connect fail at once: the camera answers the LAN search for its UID with a
wrong-authKey reject (`-68`). It does not go silent, so a connect that gets no search reply at all means
the camera is off the network or still booting, not that its credentials rotated. (That a key from before
a rotation gets the same reject as any other wrong key is assumed, not confirmed.) Recovery is simply
to **re-scan the current pairing QR**: the new AV password comes straight out of it and the new authKey
falls out of the HKDF. An integration can drive this from its re-authentication flow (`90-ha-runtime.md`)
by asking for a fresh QR rather than for typed credentials.
