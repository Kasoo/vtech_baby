# 09 — Enhanced-mode activation

Enhanced and plain modes are specified in `10-transport-session.md` ("Selecting the mode"). This
doc specifies the wire protocol that **converts a camera from plain to enhanced**; no other
mode transition is documented.

The reverse direction (enhanced → plain without factory reset) is **not characterised**: there is
no documented IOCtrl to deactivate authKey, and whether a factory reset clears the flag is itself
unverified.

> **Scope of evidence for this doc.** The activation call in §3 has **not** been run end-to-end
> against this family: the request opcode, body size, response opcode and success-timeout are
> specified against the protocol, but no camera-side acceptance of `0x7ef` from a non-parent
> client has been observed. The mode distinction and connect result codes in §1 are the ones
> `10-transport-session.md` already specifies and have been seen live in both modes for the usual
> connect/AV-login path. Every individual "not characterised" marker below flags material that is
> more specifically unverified.

> **Precautions.** Activation is state-changing and partially unverified camera-side (§5). A
> mismatch between the authKey the camera derives and the one the caller expects locks every
> subsequent client out with `-68`; the only documented recovery is a factory reset at the camera.
> Whether any status LED on the camera changes during or after activation is not characterised.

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
clients do not push a key separately.

## 2. Preconditions

Check all before sending the activation IOCtrl.

1. **The camera is reachable and plain.** A keyless `IOTC_Connect_ByUID` succeeds. (An enhanced
   camera returns `-68` to a keyless connect — `10-transport-session.md`.)
2. **The caller knows `K` and has confirmed it against the camera.** `avClientStartEx` with
   `security_mode = 0`, `account = "admin"`, password `K` must succeed.
3. **`K` is a stable per-camera value**, not a factory default / pending placeholder.
   `05-provisioning.md` §Rotation describes the parent-driven case in which a Wi-Fi change rotates
   `K`; the first-time pairing in `07-wifi-pairing.md` sets `K` deliberately via SETPASSWORD and
   does not rotate it. Activation is only safe once the caller has deliberately set `K` and
   verified it holds.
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

Await reply `0x7f0`. **Wait up to 5 seconds.** The reply body's layout and meaning are **not
characterised**; the reply's arrival is the success signal. Any reply with opcode `0x7f0`
arriving within the timeout is a success.

| Opcode | Body | Semantics |
|---|---|---|
| `0x7f0` | present, contents not characterised | arrival within 5 s = activation accepted |

If no `0x7f0` arrives within 5 s, activation is deemed failed. The camera's state at this point is
**not characterised** — treat it as potentially partially-changed and run the §4 verification
before making any further claim.

## 4. Verification

After the activation call, tear down the IOTC session and reconnect with authKey:

```
authKey = base62_8(HKDF-SHA256(salt = MASTER_KEY, ikm = K))   # 05-provisioning.md
sid = IOTC_Connect_ByUIDEx(uid, sid, {account="admin", authKey=authKey})
```

Decision ladder:

- **`sid ≥ 0`** ⇒ enhanced connect succeeded; activation is complete. Follow up with
  `avClientStartEx` `security_mode = 1`: success ⇒ DTLS is in force.
- **`sid == -68`** ⇒ the camera accepted activation, but its derived authKey ≠ the caller's. Every
  client is now locked out. Do **not** retry. Report "locked out, needs factory reset".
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

- **No deactivation opcode is documented.** The `0x7ef` body is 20 zero bytes; no variant of `0x7ef`
  with a non-zero body is specified.
- **`0x7ef` and DTLS.** Activation enables both authKey-gated IOTC connect and DTLS AV login on
  `security_mode = 1`. A camera that accepts an enhanced connect also accepts the DTLS login.
  Whether the two can be enabled separately is **not characterised**.
- **Idempotence.** The result of repeating `0x7ef` against an already-enhanced camera is **not
  characterised**. Gate the call behind the §2.1 plain check and do not re-send after success.
- **Interaction with Wi-Fi changes.** A Wi-Fi change that rotates `K` (`05-provisioning.md`
  §Rotation; `90-ha-runtime.md` error ladder) changes the derived authKey. Whether a
  previously-enhanced camera remains enhanced across such a rotation is **not characterised**.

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
