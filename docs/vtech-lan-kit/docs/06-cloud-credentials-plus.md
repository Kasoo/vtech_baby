# 06 (Plus) — Credential provisioning from the cloud account (MyVTech Baby Plus)

This is the **MyVTech Baby Plus** family (RM5766V2 and siblings). It uses a **different cloud backend** from
the Pro family in `06-cloud-credentials-pro.md`: a single VTech API host (`vtbm01`), not the
`myvtechbaby-am1` / Kalay-VSaaS hosts. The two are not interchangeable — hosts, headers, login shape, 2FA
model and the device-list endpoint all differ.

As with the Pro flow, the aim is the per-camera **UID / AV account / AV password** for a camera already
paired to the account; the LAN protocol (`10`+) and the authKey role are unchanged. **This spec is
incomplete**: the format of a populated device record is not confirmed, and whether the AV password is
returned encrypted is not confirmed. A client built from it can authenticate and reach the device list, but
must treat the device response as of unknown shape and report it rather than assume a schema.

## App-wide constants

| Constant | Value | Role |
|---|---|---|
| API host | `https://vtbm01-<region>-api.vtech.com` | the whole flow (login, 2FA, token, account, devices) |
| Eventing host | `https://vtbm01-<region>-rabbitmq.vtech.com` | AMQP push channel; not needed for credentials |
| `x-merchant-id` | `VTBM01` | merchant header, on every request |
| `x-mobile-os` | `Android,<model>` | device header, on every request |
| User-Agent | `Dart/3.13 (dart:io)` | sent on every request |
| authKey HKDF salt (master key) | as in `05-provisioning.md` (`HKDF_MASTER_KEY`) | not confirmed for this family |

`<region>` is an account/region shard (`eu`, `us`, …) fixed per account. Requests are JSON; responses are
gzip-encoded and chunked. The host is behind a WAF/CDN that sets session cookies (see the 2FA step) and
rate-limits the sign-in and verify endpoints.

### Per-install identity (not app-wide)

Two values are per-install, not shared constants:

- **`x-mobile-notification-id`** — a per-install device/notification token, sent on every request. It is the
  identity the account's trusted-device list keys on (the account record lists it under `mobiles[]` with a
  `trusted_status`). How a non-app client obtains a value the server will accept is not known.
- **The sign-in `token`** — a device/attestation value in the sign-in body (step 1), distinct from the
  bearer token. Its source is not known.

## The login + fetch sequence

All calls go to `{API} = https://vtbm01-<region>-api.vtech.com` with the merchant/device headers above;
steps 3+ also carry `authorization: Bearer <access_token>`.

```
1. POST {API}/api/v1/account/signin
      body { "token": <device/attestation>, "email": <plain email>, "password": <plain password> }
      -> 200 { "success": true, "verification_email_require": true,
               "verification_guid": "<guid>", "account_guid": "<guid>", "account_status": "a" }

2. POST {API}/api/v1/account/verify/account-signin        (on the same session cookie as step 1)
      body { "verification_code": <6-digit emailed code> }
      -> 200 { "success": true, "message": "code verified" }
      -> 400 { "error": "verification-code-invalid" }     (or 200 { "success": false })

3. GET {API}/api/v1/oauth/token
      -> 200 { "access_token": <JWT>, "token_type": "Bearer", "expires_in": 3600 }

4. PUT {API}/api/v1/account/key/pass
      body { "token": <device/attestation>, "public_key": "<RSA-2048 SPKI, PEM>" }
      -> 200 { "success": true, "message": "Public key saved" }

5. GET {API}/api/v1/account/device/
      -> 200 { "devices": [ <device>, ... ] }
```

Notes:

- **2FA.** Sign-in with a correct password returns `verification_email_require: true` and the server emails
  a code; step 2 redeems it. The challenge appears even when the account already lists the signing device as
  trusted (`trusted_status: true`). Whether an account with two-step verification turned off skips the
  challenge is not confirmed.
- **Session cookie.** The challenge is tied to the step-1 session cookie set by the WAF, not to a token in
  the body; step 2 must reuse the same cookie jar. `verification_guid` appears in step 1 and is not echoed
  in the step-2 body.
- **Bearer.** The bearer token is fetched separately (step 3), after verification; sign-in does not return it.
- **Public key.** Step 4 registers an **RSA-2048** public key on the account. A client holds the matching
  private key. It is not confirmed whether the device secret in step 5 is encrypted to this key; the
  endpoint exists and precedes the device fetch. It is also not confirmed whether the server encrypts to the
  most recently registered key or to the key present when a camera was paired. Registering a key overwrites
  the account's stored key (see *Side effect*).
- `PUT {API}/api/v1/account {"language":"<cc>"}` and `/api/v1/subscription/...` calls also occur around this
  point; neither is needed for credentials.

### Device record → credential set — not confirmed

The format of a populated `devices[]` entry is not confirmed, and whether the AV password is returned in
clear or encrypted is not confirmed. A client must emit the device response **as received** (its shape, not
its values) so the UID / AV account / AV password can be located and, if encrypted, decrypted after
inspection. Do not assume the Pro schema (`result[].info.password`): the Plus response is keyed `devices[]`
and its field names and any encryption wrapper are not known.

Once the AV password is in hand, the authKey role is the same as every other source; whether
`derive_authkey(AV password)` (the `05-provisioning.md` HKDF) reproduces the Plus LAN authKey is not
confirmed for this family. As in `06-cloud-credentials-pro.md`, the cloud record does not encode the
security mode, so a client treats the derived authKey as a candidate and falls back to keyless on `-69`.

## The RabbitMQ channel (not needed for credentials)

After login the client opens an AMQP-over-TLS connection to `{eventing host}` and authenticates SASL `PLAIN`
with a short-lived account-scoped JWT. This is live-event/push delivery and carries no credentials; a
credentials client ignores it.

## Not confirmed

- The format of a populated device record: where UID / AV account / AV password sit, and whether the AV
  password (or the whole record) is encrypted.
- Whether step 5 encrypts to the step-4 public key (so a freshly generated client keypair decrypts it), the
  padding scheme, and whether existing devices are re-encrypted to a newly registered key.
- Whether `derive_authkey` reproduces the Plus LAN authKey.
- Whether a persisted token or the `trusted_status` flag lets a later sign-in skip the emailed code.
- How a non-app client obtains a `token` and `x-mobile-notification-id` the server accepts.
- First-time pairing of a new camera (as with Pro, assumed to be a P2P action at the camera, not an HTTPS
  call).

## Side effect

Registering a public key (step 4) changes the account's stored key. The official app registers its own key
on each sign-in, so a later app sign-in overwrites a client-registered key; but between a client run and the
next app sign-in, a device secret the app fetches may be encrypted to the client's key and the app may be
unable to use it. This matters for a signed-in parent handset on a live baby monitor. A client must only run
against its own account, must make this effect explicit, and should register a key only when a device field
looks encrypted and needs decrypting.
