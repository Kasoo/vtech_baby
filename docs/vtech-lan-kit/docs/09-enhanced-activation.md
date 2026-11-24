# 09 — Enhanced-mode activation

Enhanced and plain modes are specified in `10-transport-session.md` ("Selecting the mode"). This
doc specifies the wire protocol that **converts a camera from plain to enhanced**; no other
mode transition is documented.

There is no IOCtrl that deactivates authKey (enhanced → plain directly). The camera returns to plain
only by re-entering pairing mode and taking a fresh SETPASSWORD, which clears the enhanced flag (§5):
that happens on a factory-reset re-pair, and — because the connection-loss fallback also raises the
SoftAP (`07-wifi-pairing.md` §2) — potentially after a Wi-Fi outage followed by a SETPASSWORD.

> **Not yet run end-to-end.** The activation call in §3 has not been exercised live from a non-parent
> client. The camera-side effect of `0x7ef` — the authKey it ends up expecting and the DTLS flag it
> sets — is specified here; what remains unobserved is whether a camera accepts the call live. The
> mode distinction and connect result codes in §1 have been seen live in both modes.

> **Precautions.** Activation is state-changing and has not been run end-to-end (§5). A mismatch
> between the authKey the camera derives and the one the caller expects locks every subsequent client
> out with `-68`; recovery is to re-pair the camera (factory reset, or the connection-loss fallback)
> so a SETPASSWORD can return it to plain (§5, `07-wifi-pairing.md`). Whether any status LED on the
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
It also enables the DTLS AV-login flag in the same step (see §5). The enhanced state is **persisted**
(config key `PU_SUPPORT_DTLS`) and re-applied on every reboot, so the camera stays enhanced without
a parent.

## 2. Preconditions

Check all before sending the activation IOCtrl.

1. **The camera is reachable and plain.** A keyless `IOTC_Connect_ByUID` succeeds. (An enhanced
   camera returns `-68` to a keyless connect — `10-transport-session.md`.)
2. **The caller knows `K` and has confirmed it against the camera.** `avClientStartEx` with
   `security_mode = 0`, `account = "admin"`, password `K` must succeed.
3. **`K` is a stable per-camera value**, not a factory default / pending placeholder.
   `05-provisioning.md` §Rotation describes the parent-driven case in which a Wi-Fi change rotates
   `K`; the first-time pairing in `07-wifi-pairing.md` sets `K` deliberately via SETPASSWORD, which
   SETWIFI is not expected to change. Activation is only safe once the caller has deliberately set
   `K` and verified it holds.
4. **An escape path is in hand.** If activation succeeds but the camera's derived authKey does not
   match `base62_8(HKDF(MASTER_KEY, K))` — for example because `K` silently rotated between the
   caller's SETPASSWORD and the activation — every client is locked out with `-68`. Recovery is a
   factory reset at the camera. Refuse to proceed without physical access to the camera.

## 3. The activation IOCtrl

Send IOCtrl `0x7ef` (enhanced-mode activation; VTech-private opcode, no published `IOTYPE_` name).

**Request payload** — 20 bytes, all zero:

| Offset | Size | Field | Value |
|---|---|---|---|
| `@0x00` | 20 B | `payload` (meaning not characterised) | `0x00` × 20. |

Await reply `0x7f0`. **Wait up to 5 seconds.** The reply's *arrival* is the success signal — any
`0x7f0` within the timeout means activation was accepted. The body is a 4-byte `{int32 = 1}`, but a
caller should **not** gate success on the value: treat the opcode's arrival as success and ignore the
body (the parent does not parse it). A body other than `1` is not a failure signal.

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
  key. Every client is now locked out. Recovery is to re-pair the camera (factory reset, or the
  connection-loss fallback in `07-wifi-pairing.md` §2) so a SETPASSWORD returns it to plain.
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
  no variant with a non-zero body. The route back to plain is to re-enter pairing mode and issue a
  SETPASSWORD, which clears the enhanced flag — the camera enters pairing mode on a factory-reset
  re-pair or the connection-loss fallback (`07-wifi-pairing.md` §2), and a QR re-pair runs exactly
  that SETPASSWORD.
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
