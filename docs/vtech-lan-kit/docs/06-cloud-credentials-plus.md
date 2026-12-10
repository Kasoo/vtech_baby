# 06 (Plus) — Credential provisioning from the cloud account (MyVTech Baby Plus)

This is the **MyVTech Baby Plus** family (RM5766V2 and siblings). It is a **different cloud backend** from
the Pro family in `06-cloud-credentials-pro.md`: a single self-contained VTech API (`vtbm01`), not the
`myvtechbaby-am1` / Kalay-VSaaS backend. The two are not interchangeable — the hosts, headers, login shape,
2FA model and device-list endpoint all differ.

As with the Pro flow, the goal is the per-camera **UID / AV account / AV password** for a camera already
paired to the account; the LAN protocol (`10`+) and the authKey role are unchanged. Unlike the Pro flow,
**this spec is incomplete**: the shape of a populated device record has not been observed, and whether the
AV password is returned encrypted is unresolved. Confidence is marked per item: **[observed]** on the wire,
**[unverified]** (inferred, not yet confirmed), **[unknown]** (not seen).

> **Status.** The login + token + key-registration + device-list **endpoints and order are [observed]**.
> The **device-record format and the AV-password delivery are [unknown]** — the observed account had no
> cameras (`"devices": []`). A client built from this spec can authenticate and reach the device list, but
> must **emit whatever the device endpoint returns** for inspection rather than assume a schema.

## App-wide constants

| Constant | Value | Role |
|---|---|---|
| API host | `https://vtbm01-<region>-api.vtech.com` | the whole flow (login, 2FA, token, account, devices) |
| Eventing host | `https://vtbm01-<region>-rabbitmq.vtech.com` | AMQP push channel; not needed for credentials |
| `x-merchant-id` | `VTBM01` | merchant header, on every request |
| `x-mobile-os` | `Android,<model>` | device header, on every request |
| User-Agent | `Dart/3.13 (dart:io)` | sent on every request |
| authKey HKDF salt (master key) | as in `05-provisioning.md` (`HKDF_MASTER_KEY`) | **[unverified]** for this family |

`<region>` is an account/region shard (`eu`, `us`, …) fixed per account. Requests are JSON; responses are
gzip-encoded and chunked. The API is fronted by a WAF/CDN that sets session cookies (see 2FA, below) and
applies per-endpoint rate limits (sign-in and verify are rate-limited; verify tightly).

### Per-install identity (not app-wide)

Two values are per-install, **not** shared constants:

- **`x-mobile-notification-id`** — a per-install device/notification token, sent on every request. It is the
  identity the account's trusted-device list keys on (the account record lists it under `mobiles[]` with a
  `trusted_status`). **[observed]** How a non-app client obtains or registers one is **[unknown]**.
- **The sign-in `token`** — a device/attestation value in the sign-in body (see step 1), distinct from the
  bearer token. Its origin is **[unknown]**.

## The login + fetch sequence

All calls go to `{API} = https://vtbm01-<region>-api.vtech.com`, carrying the merchant/device headers above;
steps 3+ also carry `authorization: Bearer <access_token>`.

```
1. POST {API}/api/v1/account/signin
      body { "token": <device/attestation>, "email": <plain email>, "password": <plain password> }
      -> 200 { "success": true, "verification_email_require": true,
               "verification_guid": "<guid>", "account_guid": "<guid>", "account_status": "a",
               "message": "A verification email has been sent out ..." }

2. POST {API}/api/v1/account/verify/account-signin        (reuse the session cookie from step 1)
      body { "verification_code": <6-digit emailed code> }
      -> 200 { "success": true, "message": "code verified" }
      -> 400 { "error": "verification-code-invalid", "error_description": "Invalid verification code." }

3. GET {API}/api/v1/oauth/token
      -> 200 { "access_token": <JWT>, "token_type": "Bearer", "expires_in": 3600 }

4. PUT {API}/api/v1/account/key/pass
      body { "token": <device/attestation>, "public_key": "<RSA-2048 SPKI, PEM>" }
      -> 200 { "success": true, "message": "Public key saved" }

5. GET {API}/api/v1/account/device/
      -> 200 { "devices": [ <device>, ... ] }
```

Key points:

- **2FA is required on every sign-in** **[observed]**. A correct password returns `verification_email_require:
  true` and the server emails a code; there is **no observed device-trust bypass** that skips it (even with
  `trusted_status: true` on the mobile record). This differs from the Pro flow, where a trusted device id
  logs in without a code.
- **The challenge is carried by the session cookie**, not a body token: step 1's response sets a WAF session
  cookie; step 2 must be sent on the same cookie jar. `verification_guid` appears in step 1 but is **not**
  echoed in the step-2 body. **[observed]**
- **The bearer is fetched separately** (step 3), after verification — it is not returned by sign-in.
- **The client registers its own RSA public key** (step 4) before fetching devices. The app generates an
  **RSA-2048** keypair, keeps the private key locally, and uploads the public key here. The strong
  implication is that per-device secrets (the AV password) are returned from step 5 **encrypted to the
  currently-registered public key**, to be decrypted with the matching private key — but this is
  **[unverified]** (no device record was observed). Whether the server encrypts to the *current* key at
  fetch time, or to the key registered when the camera was paired, is **[unknown]**; the register-then-fetch
  order is consistent with the former.
- The app also issues `PUT {API}/api/v1/account {"language":"<cc>"}` and subscription calls
  (`/api/v1/subscription/...`) around this point; neither is needed for credentials.

### Device record → credential set — [unknown]

The observed account owned no cameras, so `GET /api/v1/account/device/` returned `{ "devices": [] }` and
**the populated record shape was not seen**. A client must therefore **output the raw `devices[]` as
received**, plus its own RSA private key, so the UID / AV account / AV password can be located and (if
encrypted) decrypted after inspection. Do not assume the Pro schema (`result[].info.password`): the Plus
response is keyed `devices[]` and its field names and any encryption wrapper are unconfirmed.

Once the AV password is in hand, the authKey role is the same as every other source: **[unverified]** that
`derive_authkey(AV password)` (the `05-provisioning.md` HKDF) reproduces the Plus LAN authKey — expected,
but not confirmed for this family. As in `06-cloud-credentials-pro.md`, the cloud record does not encode the
security mode, so a client treats the derived authKey as a candidate and falls back to keyless on `-69`.

## The RabbitMQ channel (not needed for credentials)

After login the app opens an AMQP-over-TLS connection to `{eventing host}` and authenticates SASL `PLAIN`
with a short-lived account-scoped JWT. This is live-event/push delivery and carries **no credentials**; a
credentials client ignores it.

## Open gaps (not yet observed)

- **Populated device-record shape** — the field layout of `devices[]` for an account with a paired camera:
  where UID / AV account / AV password sit, and whether the AV password (or the whole record) is encrypted.
- **AV-password encryption** — whether step 5 encrypts to the step-4 public key (so a freshly generated
  client keypair decrypts it), the padding scheme, and whether existing devices are re-encrypted to a newly
  registered key or bound to the key present at pairing.
- **authKey derivation for this family** — confirm `derive_authkey` reproduces the Plus LAN authKey.
- **2FA reuse / token persistence** — whether a persisted token (or the `trusted_status` flag) lets a later
  sign-in skip the emailed code, or whether every sign-in needs inbox access.
- **Per-install identity provisioning** — how a non-app client obtains a `token` and
  `x-mobile-notification-id` the server will accept.
- **First-time pairing** — as with Pro, adding a *new* camera is assumed to be a P2P action at the camera,
  not an HTTPS call; unconfirmed here.

## Side effect to be aware of

Registering a public key (step 4) **mutates the account**. The official app re-registers its own key on each
login, so a later app login overwrites a client-registered key; but between a client run and the next app
login, device secrets the app fetches may be encrypted to the client's key and the app may be unable to
decrypt them. A client must only run against **its own account** and should make this effect explicit.

## Confidence

Steps 1–5, their order, headers, and the sign-in / verify / token / key-registration request and response
shapes are **[observed]**. The AV-password-encryption purpose of the registered key is **[unverified]** (a
reasoned inference from the register-then-fetch order and the endpoint name). The populated device-record
format, the authKey derivation for this family, 2FA/token reuse, and per-install identity provisioning are
**[unknown]**.
