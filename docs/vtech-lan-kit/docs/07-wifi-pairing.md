# 07 — First-time Wi-Fi pairing (SoftAP handoff)

How a factory-fresh or factory-reset camera is brought onto a target Wi-Fi network for the first
time **without a physical VTech parent handset**. Related material: `05-provisioning.md` for the
per-camera credential set from a pairing QR, `10-transport-session.md` for LAN discovery
(`IOTC_Set_LanSearchPort(32762)`) and the resulting connect sequence.

At the end of this flow the camera is on the target network, plain mode, with AV password `K`
chosen by the caller. Converting it to enhanced is the separate step in `09-enhanced-activation.md`.

> **Scope of evidence for this doc.** The PSK derivation in §3.3 has been run against a real
> camera (a workstation associated to the SoftAP first try) **and** is now confirmed from the
> camera's own firmware (same algorithm + keys — `vt_cam`, camera project
> `firmware_recon/CAM_FW_SECURITY_RE.md`). The SETPASSWORD / SETWIFI handoff in §4 has **not** been
> run end-to-end from a non-parent client, but **both handlers have now been reverse-engineered from
> the camera firmware**, so their accept conditions, field handling and replies are confirmed from
> code (noted inline). What remains unobserved is only the live end-to-end run. Markers below
> distinguish code-confirmed facts from the few items still unverified.

> **Precautions — state changes this flow makes.**
> - Pairing is a physical event (the camera user-manual gesture to put a camera into pairing mode).
> - `0x332 SETPASSWORD` **replaces the camera's AV password with K**. After it, any client holding
>   the previous AV password (including a paired parent handset) will fail to log in with the old
>   value: *AV-login* with the old password returns `AV_ER_WRONG_VIEWACCorPWD` (`-20009`); on an
>   enhanced camera, the IOTC connect itself fails first with `-68` because the authKey derives
>   from the AV password. Whether an already-paired parent handset self-heals by re-fetching the
>   current AV password is **not characterised**.
> - `0x342 SETWIFI` moves the camera to a new network; a parent handset that was co-paired on the
>   old network loses its link until the camera is re-pointed. There is no known way to roll back
>   either step from the client side; recovery is a factory reset at the camera.
> - Whether any status LED on the camera changes during pairing or after SETWIFI is **not
>   characterised**.

## 1. Lifecycle

```
factory / factory-reset camera
  |
  | camera raises its own SoftAP (WPA2-PSK, DHCP server on 192.168.71.0/24,
  | SSID of the form VTECH_XXXX_yyyy)
  v
client disassociates from current Wi-Fi, scans 2.4 GHz, finds VTECH_XXXX_yyyy
  |
  | derive PSK from BSSID (§3), associate WPA2-PSK, DHCP
  v
plain TUTK session to the camera at 192.168.71.1 (§4.1)
  |
  | 0x332 SETPASSWORD  (set AV password to K)
  | 0x342 SETWIFI      (target SSID, password, channel)
  v
camera tears down the SoftAP and joins the target network
  |
camera on the target network, plain mode, AV password K
```

## 2. Preconditions

- **Physical camera, in pairing mode.** The user-manual gesture to raise the SoftAP in pairing mode
  (pair button press-and-hold or factory-reset path) is outside the wire protocol. Confirmed from the
  camera firmware: the camera enters pairing/SoftAP mode on two camera-local conditions — its stored
  AV password is still the `26801544` default (fresh / factory-reset), or it fails to (re)join its
  configured Wi-Fi for a timeout period (connection-loss fallback). **A client cannot drive a
  provisioned camera into pairing mode over the wire** — so this flow requires either a fresh/reset
  camera (physical gesture) or, for a camera already on a network, knowledge of its current AV
  password (SETPASSWORD then works without pairing mode — §4.3).
- **Wi-Fi interface on the client** that can scan for and associate to a WPA2-PSK network, and that
  the caller is willing to move off the current association for the duration of the exchange.
- **The camera's UID.** For a product that ships a pairing QR physically (sticker / box / in the
  device's factory-reset QR), the UID is the QR's UID field (TLV type 3 in a version-5 QR; the
  third field in a version-1 QR — see `05-provisioning.md`). Whether the camera's UID can be
  learned by issuing a LAN-search broadcast on `192.168.71.0/24` after joining the SoftAP (the
  camera answers LAN search on UDP 32762 — `10-transport-session.md`) is **likely but not confirmed
  live**: the camera re-runs its IOTC init (device-name/listen) on pairing entry and keeps
  `IOTC_Set_LanSearchPort(32762)` set, so it should answer LAN search on the SoftAP subnet the same
  way it does on the home LAN. Still take the UID as a required input and do not depend on discovery.

## 3. Finding and joining the SoftAP

### 3.1. SSID

The SoftAP SSID has the form `VTECH_XXXX_yyyy`:

- `XXXX` — four-digit model identifier (for the RM5754HD this is `5754`).
- `yyyy` — **lower-case** four hex characters, the low 16 bits of the camera's MAC.

Example (synthetic): `VTECH_5754_ab12` for a camera whose MAC ends `:AB:12`. A scan of the 2.4 GHz
band for SSIDs beginning `VTECH_` finds the pairing AP. Clients SHOULD compare the suffix
case-insensitively (the SSID broadcast case is as above, but some scanners normalise case).

### 3.2. BSSID — the real input to the PSK

The SoftAP's BSSID is a **locally-administered address**: byte 0 has the LAA bit `0x02` set. It
may differ from the camera's wired MAC. The PSK derivation below operates on the **BSSID exactly
as the scanner reports it**, upper-case hex, colon-separated, 17 characters. Do not substitute
any other MAC the camera may expose (Ethernet MAC on a wired interface, Bluetooth MAC, etc.).

Example (synthetic):

- camera wired MAC: `00:11:22:33:AB:12`
- SoftAP BSSID:     `02:11:22:33:AB:12` (byte 0 has `0x02` set; the rest matches the wired MAC)

The specific relation "SoftAP BSSID = wired MAC with `0x02` ORed into byte 0" has been **seen on
one camera**; it is **unverified on other cameras** of this family. Do not rely on computing the
BSSID from a stored MAC — scan for it. (The camera firmware derives the PSK from its **`wlan1`
interface MAC** — i.e. the SoftAP BSSID — read from `/sys/class/net/wlan1/address`, confirming the
BSSID, not the wired MAC, is the PSK input.)

### 3.3. PSK derivation

The SoftAP uses WPA2-PSK. The PSK is a deterministic function of the BSSID and two 16-byte AES-128
keys (`SOFTAP_KEY_A`, `SOFTAP_KEY_B`) — app-wide constants, the same for every camera of this
family, not rotating. They are embedded as byte values in `../client/vtech_provision.py` alongside
the QR constants.

**Construction.** Form the 18-byte input `B = bssid_string[0..17]` where the first 17 bytes are the
BSSID string (upper-case, colon-separated) and byte 17 is a NUL. The PSK uses only one 16-byte
output block, so the two AES operations below each use ECB over a single block:

```
# Block 0 — ECB of the first 16 bytes of the BSSID string with KEY_A:
C0 = AES_ECB(SOFTAP_KEY_A, B[0:16])

# Tail block — the two trailing bytes of B are XORed into the first two
# bytes of C0, the remaining 14 bytes come straight from C0:
TAIL_IN  = bytes([ B[16] ^ C0[0],
                   B[17] ^ C0[1] ]) + C0[2:16]
C1       = AES_ECB(SOFTAP_KEY_A, TAIL_IN)

# Final transform with KEY_B over (C0 XOR C1):
FINAL    = AES_ECB(SOFTAP_KEY_B, [ C0[i] ^ C1[i] for i in 0..15 ])

# PSK is the hex rendering of the first 8 output bytes, each formatted
# with %x (NOT %02x) — one hex character per byte with value < 16, two
# otherwise. The PSK is therefore 8..16 hex characters long.
PSK = "".join("%x" % byte for byte in FINAL[0:8])
```

**All 17 characters of the BSSID string affect the PSK.** The trailing NUL (byte 17) is fixed to
zero and therefore does not contribute variable entropy.

**Test vectors (synthetic BSSIDs).** The reference client's self-test exercises these; implementors
should match them exactly:

| BSSID | PSK |
|---|---|
| `02:11:22:33:AB:12` | `5b2c5ad47439e36d` |
| `02:11:22:33:AB:13` | `2f938c6ce6917bd1` |
| `02:11:22:33:AB:1F` | `8c279c5c440fa4e` |
| `02:11:22:33:AB:22` | `32e2891fcd29a20` |

The first two differ only in the BSSID's last hex nibble; their PSKs differ — confirming that the
last nibble DOES contribute to the result.

### 3.4. Association

Associate to the SoftAP using the derived PSK and WPA2-PSK. The camera runs a DHCP server on
`192.168.71.0/24` and answers at **`192.168.71.1`**.

## 4. Provisioning the camera over the SoftAP

The provisioning exchange is two IOCtrls on a plain TUTK session.

### 4.1. Open the plain session

The camera is at a known IP (`192.168.71.1`) and a known UID (from the pairing QR, §2). Two options:

1. **LAN-search on the SoftAP subnet.** Call `IOTC_Set_LanSearchPort(32762)` and issue the SDK's
   LAN-search broadcast. The camera replies and `IOTC_Connect_ByUID` then connects.
2. **Direct connect by UID.** `IOTC_Connect_ByUID(uid, sid)` as usual (`10-transport-session.md`).
   The SDK's own LAN-search runs during this call.

Either way, proceed to `avClientStartEx` with `security_mode = 0` (plain), `account = "admin"`, and
`password = oldpasswd` from §4.2. The AV-login password and the `oldpasswd` field of SETPASSWORD
are the **same value**: the camera's current AV password at the time of the call.

### 4.2. The "current AV password" input

For a **factory-fresh or factory-reset, never-provisioned** camera, the current AV password is the
built-in default **`26801544`** — confirmed from the camera firmware: the "get current password"
routine falls back to this literal when nothing is stored, and the camera treats itself as
unprovisioned (and raises its pairing SoftAP) precisely while the stored password is still
`26801544`. Treat `oldpasswd` as a tool input defaulting to `26801544`, and if that is rejected try,
in order:

1. `26801544` (the firmware default — try first).
2. The AV password decoded from a pairing QR shipped with the camera (if any).
3. An empty string / a 32-byte buffer of zeros. **Unverified on this family.**

If the AV login in §4.1 fails, the `oldpasswd` is wrong for the session; try the next candidate
(a new session is needed per attempt). Do not loop indefinitely — the camera's lockout behaviour on
repeated failures is **not characterised**.

### 4.3. SETPASSWORD — choose the AV password K

Send IOCtrl `0x332 SETPASSWORD`, 64 bytes:

| Offset | Size | Field | Value |
|---|---|---|---|
| `@0x00` | 32 B | `oldpasswd` | Camera's current AV password (same value as §4.1), NUL-padded. |
| `@0x20` | 32 B | `newpasswd` | The chosen AV password `K`, NUL-padded. |

Await reply `0x333 SETPASSWORD_RESP`, 8 bytes (`int32 result` at `@0x00`, `reserved[4]` at `@0x04`):

- `result == 0` ⇒ success. The camera's AV password is now `K`, both for subsequent AV logins
  and for the derived authKey when enhanced is activated later (`05-provisioning.md`:
  `authKey = base62_8(HKDF-SHA256(salt = MASTER_KEY, ikm = K))`).
- `result != 0` ⇒ failure, typically because `oldpasswd` was wrong. Fields after `result` are
  reserved. The current session's AV-login credentials remain the old ones; a subsequent SETWIFI on
  the same session would still use the camera's old AV password.

The reply is 8 bytes.

**Accept condition (from the camera firmware).** The camera accepts SETPASSWORD only if `oldpasswd`
matches its current password — **unless it is in pairing mode**, which bypasses the check. So a
first-time pairing (camera freshly in pairing mode) is accepted even if `oldpasswd` is not yet
known; a camera already on a network requires the correct `oldpasswd`. Two side effects, both
confirmed from firmware: setting the password **while in pairing mode forces the camera to plain**
(it clears its enhanced flag); and if the camera is **already enhanced**, changing the password
**re-derives and re-registers its authKey from the new password** (the authKey co-rotates with the
AV password — the rotation mechanism `05-provisioning.md` §Rotation left unverified).

### 4.4. SETWIFI — hand over the target network

Send IOCtrl `0x342 SETWIFI`, 76 bytes (`0x4c`):

| Offset | Size | Field | Value |
|---|---|---|---|
| `@0x00` | 32 B | `ssid` | Target network SSID, NUL-padded. |
| `@0x20` | 32 B | `password` | Target network WPA2-PSK, NUL-padded. |
| `@0x40` | 1 B  | `mode` | Published SDK enum `AVIOTC_WIFIAPMODE_*`. **Set `0`** to let the camera autodetect (see below). |
| `@0x41` | 1 B  | `enctype` | Published SDK enum `AVIOTC_WIFIAPENC_*`. **Set `0`** to let the camera autodetect. Confirmed from firmware: when **either** `mode` or `enctype` is `0`, the camera runs `iwlist … scanning`, finds the target SSID, and derives the security (WEP/WPA/WPA2 × TKIP/CCMP × PSK) from the beacon itself — so `0/0` means "scan and figure it out", the safe choice for a caller that only has SSID + PSK. |
| `@0x42` | 1 B  | `channel` | **VTech-specific use of the first SDK-reserved byte** — 2.4 GHz channel number (`1`..`14`). Confirmed from firmware: used directly if in `1..14`, otherwise the camera **defaults to channel 6**. Set `0` to accept the default. |
| `@0x43` | 9 B  | `reserved` | Zero. |

The published SDK struct is `SMsgAVIoctrlSetWifiReq { char ssid[32]; char password[32]; byte mode;
byte enctype; byte reserved[10]; }` — 76 bytes. VTech's firmware re-uses the first byte of the
reserved area as the channel hint, so the on-the-wire layout is the same size but the first
reserved byte carries meaning.

Await reply `0x343 SETWIFI_RESP`, `int32 result; byte reserved[4]` (8 bytes). Confirmed from
firmware: the camera sends `result = 0` **immediately, before attempting to join** — so `0x343` is
a *receipt that the request was accepted*, **not** a confirmation that the camera reached the target
network. Do not read success of the join from it. The camera then reconfigures Wi-Fi, tears down the
SoftAP and tries to join — the TUTK session is lost at that point; verify connectivity afterwards
(§5, §6).

**Revert-to-SoftAP shortcut (from firmware).** An **empty `ssid`**, or `ssid = "VTECH"` with
`password = "12345Qwert"`, does not join a network — it makes the camera restore its internal SoftAP
defaults. (`VTECH` / `12345Qwert` is the camera's built-in default AP credential pair.) Avoid these
values as a real target SSID/PSK.

If the camera fails to join the target network (bad PSK, no coverage, DHCP failure), it **falls back
to pairing/SoftAP mode** after a retry timeout (confirmed from the camera firmware: a monitor thread
reverts to SoftAP when it cannot (re)join). So a failed handoff is recoverable — the camera comes
back up on its `VTECH_XXXX_yyyy` SoftAP and the exchange can be retried — rather than requiring a
factory reset. (A reset is still the way to return a *successfully-joined* camera to pairing.)

## 5. After the handoff

- Rejoin the target network (or any network with route reachability to it) and run the standard
  connect (`10-transport-session.md`) with the UID and AV password `K`. The camera is **plain**.
- The SoftAP SSID remains available for same-LAN direct-connect use after pairing; its PSK follows
  §3.3 against the camera's current SoftAP BSSID.
- To convert to enhanced: `09-enhanced-activation.md`.

## 6. Interaction with the rotation statement in `05-provisioning.md`

`05-provisioning.md` §Rotation states that the AV password rotates on a Wi-Fi change driven by an
already-paired client. The **mechanism** of that rotation (whether an already-paired client issues
SETPASSWORD alongside SETWIFI, or the camera rotates `K` on its own at a Wi-Fi change) is
**unverified** here. Likewise, whether the SETWIFI step in §4.4 of this doc rotates `K` or leaves
it as the caller set it in §4.3 is **unverified** against this family — the §4 exchange has not
been run end-to-end. Implementations should verify the resulting AV password after the handoff
rather than assume `K` is unchanged.

## 7. What is not characterised

- The physical pairing gesture itself (which button/hold resets the camera into the unprovisioned
  state) — a hardware detail outside the wire protocol. *(The firmware conditions that then raise the
  SoftAP — default password, or connection-loss fallback — are characterised, §2.)*
- Whether an already-paired parent handset self-heals after SETPASSWORD.
- Camera's rate-limit / lockout behaviour on repeated failed `oldpasswd` attempts.
- Live confirmation that the UID is LAN-search-discoverable on the SoftAP subnet (§2 — expected from
  the firmware's listen path, not yet run live).
- Status-LED behaviour during pairing and after SETWIFI.

Now characterised from the camera firmware (no longer open): factory `oldpasswd` = `26801544`
(§4.2); `0x343` body (`result=0`, sent pre-join, §4.4); `channel` default 6 and range 1–14 (§4.4);
`mode=0`/`enctype=0` autodetect behaviour (§4.4); SoftAP/pairing entry conditions and the fact a
client cannot force pairing over the wire (§2); recovery when the camera cannot join — it falls back
to its SoftAP (§4.4).
