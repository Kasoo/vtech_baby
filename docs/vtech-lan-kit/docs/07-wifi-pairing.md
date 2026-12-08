# 07 — First-time Wi-Fi pairing (SoftAP handoff)

How a camera in pairing mode (factory-fresh, reset, or put there by the pairing gesture, §2) is brought
onto a target Wi-Fi network **without a physical VTech parent handset**. Related material:
`05-provisioning.md` for the per-camera credential set from a pairing QR, `10-transport-session.md` for
LAN discovery (`IOTC_Set_LanSearchPort(32762)`) and the resulting connect sequence.

At the end of this flow the camera is on the target network, plain mode, with AV password `K`
chosen by the caller. Converting it to enhanced is the separate step in `09-enhanced-activation.md`.

> **Partly run live.** The PSK derivation in §3 has been run against a real camera's SoftAP. The
> pairing-mode login (§2) and a SETPASSWORD in pairing mode (§4.3) have been run from a non-parent
> client, on the home LAN. SETWIFI (§4.4) has not been sent by anything but a parent handset, so the
> full first-time handoff has not been run from start to finish. Items still unknown are called out as
> "not characterised".

> **Precautions — state changes this flow makes.**
> - Pairing is a physical event (the pairing gesture at the camera, §2).
> - `0x332 SETPASSWORD` **replaces the camera's AV password with K**. After it, any client holding
>   the previous AV password (including a paired parent handset) will fail to log in with the old
>   value: *AV-login* with the old password returns `AV_ER_WRONG_VIEWACCorPWD` (`-20009`); on an
>   enhanced camera, the IOTC connect itself fails first with `-68` because the authKey derives
>   from the AV password. Whether an already-paired parent handset self-heals by re-fetching the
>   current AV password is **not characterised**.
> - `0x342 SETWIFI` moves the camera to a new network; a parent handset that was co-paired on the
>   old network loses its link until the camera is re-pointed. There is no client-side opcode to roll
>   back either step. An enhanced camera returns to plain only by taking a SETPASSWORD in pairing mode
>   (§4.3), which takes the pairing gesture (or the connection-loss fallback, §2).
> - Whether any status LED on the camera changes during pairing or after SETWIFI is **not
>   characterised**.

## 1. Lifecycle

```
camera in pairing mode (§2)
  |
  | its own SoftAP is up (WPA2-PSK, DHCP server on 192.168.71.0/24,
  | SSID of the form VTECH_XXXX_yyyy); it is up outside pairing mode too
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
camera joins the target network; the SoftAP stays up alongside it
  |
camera on the target network, plain mode, AV password K
```

## 2. Preconditions

- **Physical camera, in pairing mode.** The pairing gesture is outside the wire protocol. On the
  RM5754HD it is: hold the pair button while powering the camera on, until it beeps and says "Ready to
  start pairing"; the status light then blinks green and orange alternately, fast. The gesture works on
  a provisioned camera, plain or enhanced, as well as a fresh one. The camera also treats itself as
  unprovisioned while its stored AV password is still the factory default (§4.2), and falls back to
  pairing after failing to (re)join its configured Wi-Fi for a timeout period (connection-loss
  fallback). **A client cannot drive a camera into pairing mode over the wire.** For a camera already on
  a network, a client that knows its current AV password can change it without pairing mode (§4.3).

  The connection-loss fallback means a Wi-Fi outage can put a provisioned camera back into a pairing
  state. Whether that state is the same as the gesture's (the relaxed login below, the SETPASSWORD
  `oldpasswd` bypass of §4.3, the three-minute limit) is **not characterised**. If it is, a caller that
  reaches the SoftAP during an outage can set the AV password and force the camera to plain.

  **In pairing mode the login is relaxed to the factory default, whatever is stored.** The IOTC connect
  takes no authKey (an authKey connect gets result 6, `NoKeyAuth`, even on an enhanced camera), DTLS is
  off, and the AV login accepts only account `admin` with the factory default password
  (`FACTORY_AV_PASSWORD`, §4.2): the stored password is refused (`login_rejected: 3`). A client that
  sees result 6 and then a refused login from a camera it knows may be looking at pairing mode, not at
  changed credentials. Pairing mode lasts about three minutes; if it ends with no SETPASSWORD, the camera
  goes back to its stored settings: same mode, same AV password, same authKey.

  In pairing mode the camera may stay on its configured network as well as raising the SoftAP, or leave
  it; both have been seen, and what decides is **not characterised**. A client on the home LAN should
  try there first and fall back to the SoftAP.

  **The SoftAP is not only for pairing.** A provisioned camera keeps its SoftAP up alongside its
  connection to the configured network, on the same channel (it follows that network's channel). A
  parent handset uses it when it has no network of its own (its direct, "peer to peer" mode).
- **Wi-Fi interface on the client** that can scan for and associate to a WPA2-PSK network, and that
  the caller is willing to move off the current association for the duration of the exchange.
- **The camera's UID.** For a product that ships a pairing QR physically (sticker / box / in the
  device's factory-reset QR), the UID is the QR's UID field (TLV type 3 in a version-5 QR; the
  third field in a version-1 QR — see `05-provisioning.md`). Whether the camera's UID can be
  learned by issuing a LAN-search broadcast on `192.168.71.0/24` after joining the SoftAP (the
  camera answers LAN search on UDP 32762 — `10-transport-session.md`) is **not confirmed live**:
  the camera keeps `IOTC_Set_LanSearchPort(32762)` set and re-runs its listen path on pairing entry,
  so it should answer LAN search on the SoftAP subnet the same way it does on the home LAN, but this
  has not been observed. Take the UID as a required input and do not depend on discovery.

## 3. Finding and joining the SoftAP

### 3.1. SSID

The SoftAP SSID has the form `VTECH_XXXX_yyyy`:

- `XXXX` — four-digit model identifier (for the RM5754HD this is `5754`).
- `yyyy` — **lower-case** four hex characters, the low 16 bits of the camera's **SoftAP interface
  MAC** — i.e. the SoftAP BSSID (§3.2), not necessarily the wired MAC.

Example (synthetic): `VTECH_5754_ab12` for a SoftAP BSSID ending `:AB:12`. A scan of the 2.4 GHz
band for SSIDs beginning `VTECH_` finds the pairing AP. Clients SHOULD compare the suffix
case-insensitively (the SSID broadcast case is as above, but some scanners normalise case).

### 3.2. BSSID — the real input to the PSK

The PSK is derived from the **SoftAP BSSID**, not from any MAC the camera exposes elsewhere
(Ethernet MAC on a wired interface, Bluetooth MAC, etc.). The SoftAP BSSID is a
**locally-administered address**: byte 0 has the LAA bit `0x02` set, and it may differ from the
camera's wired MAC.

Example (synthetic):

- camera wired MAC: `00:11:22:33:AB:12`
- SoftAP BSSID:     `02:11:22:33:AB:12` (byte 0 has `0x02` set; the rest matches the wired MAC)

The relation "SoftAP BSSID = wired MAC with `0x02` ORed into byte 0" held on the one RM5754HD
checked, but is **not verified across cameras of this family** — do not compute the BSSID from a stored MAC; scan for it and derive the
PSK from the BSSID the scan reports.

**Normalise the BSSID to upper-case hex before deriving.** Scanners (e.g. `iw`) commonly report the
BSSID in lower-case, and the derivation operates on the upper-case hex string — a lower-case input
produces a different, wrong PSK. Use the 17-character colon-separated upper-case form
(e.g. `02:11:22:33:AB:12`).

### 3.3. PSK derivation

The SoftAP uses WPA2-PSK. The PSK is a deterministic function of the BSSID and two 16-byte AES-128
keys (`SOFTAP_KEY_A`, `SOFTAP_KEY_B`) — app-wide constants, the same for every camera of this
family, not rotating. They are embedded as byte values in `../client/vtech_provision.py` alongside
the QR constants.

**Construction.** Form the 18-byte input `B` whose first 17 bytes are the BSSID string (upper-case,
colon-separated: `AA:BB:CC:DD:EE:FF`) and whose byte 17 is a NUL (`0x00`). The PSK uses only one
16-byte output block, so the **three** AES operations below each run ECB over a single block:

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
should match them exactly (all BSSIDs upper-case):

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

In pairing mode this is always the factory default (§2), whatever password is stored. The candidates
below apply to a camera that is unprovisioned but not in pairing mode.

For a **factory-fresh or factory-reset, never-provisioned** camera, the current AV password is the
built-in default (`FACTORY_AV_PASSWORD` in `../client/vtech_provision.py`): the camera's
"get current password" routine falls back to this literal when nothing is stored, and the camera
treats itself as unprovisioned (and raises its pairing SoftAP) precisely while the stored password
is still that default. Treat `oldpasswd` as a tool input defaulting to `FACTORY_AV_PASSWORD`, and if
that is rejected try:

1. `FACTORY_AV_PASSWORD` (the built-in default — try first).
2. The AV password decoded from a pairing QR shipped with the camera (if any).

(An empty string / zero buffer is not a useful candidate: the camera substitutes the built-in default
when nothing is stored, so there is no "blank" password to log in with.)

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
  reserved.

**Accept condition.** The camera accepts SETPASSWORD only if `oldpasswd` matches its current
password — **unless it is in pairing mode**, which bypasses the check. So a first-time pairing
(camera freshly in pairing mode) is accepted even if `oldpasswd` is not yet known; a camera already
on a network requires the correct `oldpasswd`. Two side effects: setting the password **while in
pairing mode forces the camera to plain** (it clears any enhanced flag); and if the camera is
**already enhanced** and the password is changed outside pairing, it **re-derives and re-registers
its authKey from the new password** (the authKey co-rotates with the AV password).

**SETPASSWORD alone ends pairing mode.** No SETWIFI has to follow: the camera leaves pairing mode,
keeps its configured network and is reachable again within seconds, with no reboot. Setting `K` to
the password the camera already had (`oldpasswd` is ignored in pairing mode) therefore returns an
enhanced camera to plain with its password, and every client's stored password, unchanged. This is
the way back from enhanced mode (`09-enhanced-activation.md` §5).

**Effect on the live session.** In this pairing flow the camera is plain (SETPASSWORD in pairing
mode forces plain), so no authKey re-registration happens: the already-authenticated AV session
stays up and the caller continues to SETWIFI (§4.4) on the **same session**. Changing the stored
password does not re-authenticate the live session. (The enhanced-camera case is different: when
SETPASSWORD re-registers the authKey on an enhanced camera, the camera restarts its IOTC login and
the session drops — the caller must reconnect with the authKey derived from the new password. That
does not arise in this plain pairing flow; see `09-enhanced-activation.md`.)

### 4.4. SETWIFI — hand over the target network

Send IOCtrl `0x342 SETWIFI`, 76 bytes (`0x4c`):

| Offset | Size | Field | Value |
|---|---|---|---|
| `@0x00` | 32 B | `ssid` | Target network SSID, NUL-padded. |
| `@0x20` | 32 B | `password` | Target network WPA2-PSK, NUL-padded. |
| `@0x40` | 1 B  | `mode` | Published SDK enum `AVIOTC_WIFIAPMODE_*`. **Set `0`** to let the camera autodetect (see below). |
| `@0x41` | 1 B  | `enctype` | Published SDK enum `AVIOTC_WIFIAPENC_*`. **Set `0`** to let the camera autodetect. When **either** `mode` or `enctype` is `0`, the camera scans for the target SSID and derives the security (WEP/WPA/WPA2 × TKIP/CCMP × PSK) from its beacon — so `0/0` means "scan and figure it out", the safe choice for a caller that only has SSID + PSK. |
| `@0x42` | 1 B  | `channel` | **VTech-specific use of the first SDK-reserved byte** — 2.4 GHz channel number. Used directly when it is `1..14`; any other value (including `0`) makes the camera fall back to channel 6. See the channel note below. |
| `@0x43` | 9 B  | `reserved` | Zero. |

The published SDK struct is `SMsgAVIoctrlSetWifiReq { char ssid[32]; char password[32]; byte mode;
byte enctype; byte reserved[10]; }` — 76 bytes. This family uses the first byte of the reserved area
as the channel hint, so the on-the-wire layout is the same size but the first reserved byte carries
meaning.

**Channel — what to send.** The handler uses the byte directly when it is `1..14` and otherwise
tunes to channel 6. When `mode`/`enctype` are `0` the camera also scans for the SSID, but whether a
scanned channel overrides the byte when the two differ is **not characterised**. So do not rely on
`0` (= channel 6) for an AP that is not on channel 6: **send the target AP's actual 2.4 GHz channel**
(from the caller's own scan). Use `0` only when the target is known to be on channel 6 or the
channel is unknown and channel 6 is acceptable.

**SETWIFI and the AV password.** The payload carries only the target-network fields (SSID, PSK,
mode/enctype, channel). SETWIFI **is not known to change the AV password**: a rotation `K → K'` is a
separate `0x332 SETPASSWORD` the client sends alongside the Wi-Fi change (`05-provisioning.md`
§Rotation), not something SETWIFI carries. Whether the camera ever changes `K` by itself — on a Wi-Fi
change, or via the revert-to-SoftAP shortcut below — is **not confirmed**, so verify `K` after the
handoff (§6) rather than assume it.

Await reply `0x343 SETWIFI_RESP`, `int32 result; byte reserved[4]` (8 bytes). The camera sends
`result = 0` **immediately, before attempting to join** — so `0x343` is a *receipt that the request
was accepted*, **not** a confirmation that the camera reached the target network. Do not read success
of the join from it. The camera then reconfigures Wi-Fi and tries to join, and the TUTK session is
lost at that point; verify connectivity afterwards (§5, §6). Whether the SoftAP goes down during the
join is **not characterised**; a provisioned camera has it up alongside its network (§2).

**Revert-to-SoftAP shortcut.** An **empty `ssid`**, or the camera's built-in default AP pair
(`SOFTAP_DEFAULT_SSID` / `SOFTAP_DEFAULT_PSK` in `../client/vtech_provision.py`), does not join a
network — it makes the camera restore its internal SoftAP defaults. Avoid these values as a real
target SSID/PSK. Whether this revert also resets the AV password is **not characterised**.

**If the join fails** (bad PSK, no coverage, DHCP failure), the camera falls back to pairing/SoftAP
mode after a retry timeout (a monitor thread reverts to SoftAP when it cannot (re)join). So a failed
handoff is recoverable — the camera comes back up on its `VTECH_XXXX_yyyy` SoftAP and the exchange
can be retried — rather than requiring a factory reset. The retry-timeout duration is **not
characterised**. Note that on the retry the camera's stored AV password is now **`K`** (SETPASSWORD
in §4.3 already succeeded), not the factory default: open the retry session with `oldpasswd = K`,
since the AV login in §4.1 uses the current password. The accepted SETPASSWORD in §4.3 also ended
pairing mode, but the connection-loss fallback re-enters pairing mode when the join fails, so the
SETPASSWORD `oldpasswd` bypass (§4.3) applies again on the retry, if that fallback state is the same as
the gesture's (§2). A *successfully-joined* camera returns to pairing mode with the pairing gesture.

## 5. After the handoff

- Rejoin the target network (or any network with route reachability to it) and run the standard
  connect (`10-transport-session.md`) with the UID and AV password `K`. The camera is **plain**.
- To convert to enhanced: `09-enhanced-activation.md`.

## 6. Relationship to the rotation statement in `05-provisioning.md`

`05-provisioning.md` §Rotation states that the AV password rotates on a Wi-Fi change or "update
security key" re-pair driven by an already-paired client. That rotation is the already-paired client
issuing `0x332 SETPASSWORD` with a new key alongside the Wi-Fi change; SETWIFI is not known to change
the AV password itself (§4.4), and whether the camera ever changes `K` by itself is not confirmed. For
the first-time pairing in this doc the caller sets `K` deliberately via SETPASSWORD and SETWIFI is not
expected to change it. The §4 exchange has not been run end-to-end, so an implementation should still
**verify the resulting AV password after the handoff** rather than assume `K` is unchanged.

## 7. What is not characterised

- The pairing gesture on models other than the RM5754HD (§2 gives the RM5754HD's).
- Whether the connection-loss fallback is the same state as the gesture's pairing mode (§2).
- Whether the SoftAP goes down while the camera joins a network after SETWIFI (§4.4).
- What decides whether a camera in pairing mode stays on its configured network (§2).
- Camera's rate-limit / lockout behaviour on repeated failed `oldpasswd` attempts (§4.2).
- The retry-timeout duration before a failed join reverts to SoftAP (§4.4).
- Whether a scanned channel overrides the channel byte when they differ (§4.4).
- Status-LED behaviour during pairing and after SETWIFI.
