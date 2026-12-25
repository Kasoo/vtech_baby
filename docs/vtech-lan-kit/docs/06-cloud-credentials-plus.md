# 06 (Plus) — Credential provisioning from the cloud account (MyVTech Baby Plus)

This is the **MyVTech Baby Plus** family (RM5766V2 and siblings). It uses a **different cloud backend** from
the Pro family in `06-cloud-credentials-pro.md`: a single VTech API host (`vtbm01`), not the
`myvtechbaby-am1` / Kalay-VSaaS hosts. The two are not interchangeable — hosts, headers, login shape, 2FA
model and the device-list endpoint all differ.

As with the Pro flow, the aim is the per-camera **UID / AV account / AV password** for a camera already
paired to the account; the LAN protocol (`10`+) and the authKey role are unchanged. The cloud is not the only
route to these: once a Baby Plus camera has been set up on the home router from its parent unit, its
credentials are expected to appear in the parent unit's pairing QR (`05-provisioning.md`), which would
provision it offline without this flow. Pro-family QRs are seen to carry credentials; the router-setup
condition itself has not been observed on either family. The **authentication
flow is fully mapped**: sign-in, emailed 2FA (when the account asks for it), registering a generated RSA
public key, and signing every subsequent request with `x-request-signature` (construction below) get a
client through `oauth/token` and to the device list. The **device record is only partly known**: a camera's
record has `data.uid` and `data.pid`, and `data.pid` is the AV password on one RM5766V2 but did not
authenticate on another ("Device record" below). A client treats the rest of the response as of unknown
shape and reports it rather than assuming a schema.

## App-wide constants

| Constant | Value | Role |
|---|---|---|
| API host | `https://vtbm01-<region>-api.vtech.com` | the whole flow (login, 2FA, token, account, devices) |
| Eventing host | `https://vtbm01-<region>-rabbitmq.vtech.com` | AMQP push channel; not needed for credentials |
| `x-merchant-id` | `VTBM01` | merchant header, on every request |
| `x-mobile-os` | `Android,<model>` | device header, on every request |
| User-Agent | `Dart/3.13 (dart:io)` | sent on every request |
| authKey HKDF salt (master key) | as in `05-provisioning.md` (`HKDF_MASTER_KEY`) | derives the authKey; the same value works on this family |

`<region>` is an account/region shard (`eu`, `us`, …) fixed per account. Requests are JSON; responses are
gzip-encoded and chunked. The host is behind a WAF/CDN that sets session cookies (see the 2FA step) and
rate-limits the sign-in and verify endpoints.

### Per-install identity (not app-wide)

Two values are per-install, not shared constants:

- **`x-mobile-notification-id`** — a 16-hex-character per-install id, sent on every request. It is the
  identity the account's trusted-device list keys on (the account record lists it under `mobiles[]` with a
  `trusted_status`). A **self-chosen 16-hex value is accepted**: the server only remembers which values it
  has trusted, it does not require an app-issued one. The reference client derives a stable id as
  `HMAC(machine-id, salt + email)[:16 hex]`, so repeat runs reuse one trusted-device entry.
- **The `token` field** — present in the sign-in body (step 1) and the key-registration body (step 3),
  distinct from the bearer. It is **not a validated gate**: an empty `token` is accepted at both sign-in and
  key registration. It is otherwise a short 6-character mixed-case alphanumeric value; what it encodes, and
  whether it is static or per-request, is unknown.

## The login + fetch sequence

All calls go to `{API} = https://vtbm01-<region>-api.vtech.com` with the merchant/device headers above.
Sign-in, verify and key registration are authenticated by the WAF session cookie; **every request from
`oauth/token` (step 4) onward carries `x-request-signature`** (construction below), and requests after
`oauth/token` also carry `authorization: Bearer <access_token>`.

```
1. POST {API}/api/v1/account/signin                       (unsigned; sets the session cookie)
      body { "token": <6-char value>, "email": <plain email>, "password": <plain password> }
      -> 200 { "success": true, "verification_email_require": <bool>,
               "verification_guid": <guid|null>, "account_guid": "<guid>", "account_status": "a" }

2. POST {API}/api/v1/account/verify/account-signin        (unsigned; same session cookie as step 1)
      body { "verification_code": <6-digit emailed code> }   -- only if verification_email_require is true
      -> 200 { "success": true, "message": "code verified" }
      -> 400 { "error": "verification-code-invalid" }     (or 200 { "success": false })

3. PUT {API}/api/v1/account/key/pass             (need not be signed; the session cookie authenticates it)
      body { "token": <6-char value>, "public_key": "<RSA-2048 SPKI, PEM>" }
      -> 200 { "success": true, "message": "Public key saved" }

4. GET {API}/api/v1/oauth/token                           (SIGNED with the key from step 3)
      -> 200 { "access_token": <JWT>, "token_type": "Bearer", "expires_in": 3600 }

5. GET {API}/api/v1/account/device/                       (SIGNED; + Bearer)
      -> 200 { "devices": [ <device>, ... ] }              (empty list if no camera is paired)
```

Notes:

- **2FA.** When sign-in returns `verification_email_require: true` the server emails a code and step 2
  redeems it on the same cookie. The flag depends on the account's two-step-verification setting **and
  whether the `x-mobile-notification-id` is already trusted**: with two-step off it is always false; with
  two-step on it is false for an id the account has previously trusted (so a returning id skips the email)
  and true for a fresh/untrusted id. An id becomes trusted by completing the emailed code once. So after a
  first 2FA'd run, later runs reusing the same id need no code.
- **Session cookie.** The challenge and the key-registration PUT are authenticated by the step-1 session
  cookie set by the WAF, not by a signature. Step 2 and step 3 must reuse the same cookie jar.
- **Order matters.** Registration (step 3) precedes `oauth/token` (step 4): `oauth/token` is the first
  *signed* request, so a key must already be registered for its signature to verify against. A brand-new
  key's first `PUT` **need not be signed**: the post-sign-in session cookie authenticates it, and a
  brand-new key has no prior signature to offer.
- **Request signing — the authentication gate.** Every request from step 4 onward carries
  `x-request-timestamp` (epoch ms) and **`x-request-signature`**, a base64 **RSA-2048 PKCS#1 v1.5 signature
  over SHA-256** of a canonical JSON of the request (next section), made with the private key whose public
  half was registered at step 3. Without it `GET /api/v1/oauth/token` returns
  **`401 "Authentication failed due to signature not found."`** The sign-in `token` field is **not** this
  gate — sign-in and 2FA succeed with a random `token` and a self-chosen `x-mobile-notification-id`.
- **Public key use.** The registered key signs requests (above). No device secret encrypted to it is known
  (see "Device record"). Registering a key writes only the caller's own device
  entry, not a shared account slot (see *Key registration is per-device*).
- `PUT {API}/api/v1/account {"language":"<cc>"}` and `/api/v1/subscription/...` signed calls also occur
  around this point; neither is needed for credentials.

### `x-request-signature` construction

The value signed for a request is a **canonical JSON string** of the request, built like this:

```json
{"body":{...},"endpoint":"/api/v1/...","header":{"content-type":"application/json; charset=utf-8",
"x-merchant-id":"VTBM01","x-mobile-notification-id":"<16-hex>","x-mobile-os":"Android,<model>",
"x-request-timestamp":"<epoch-ms>"},"host":"https://vtbm01-<region>-api.vtech.com","method":"<METHOD>"}
```

- **Keys sorted** at every level (top level `body, endpoint, header, host, method`; `header` sorted too),
  **compact separators** (`,` and `:`, no whitespace), and strings emitted as **raw UTF-8** — non-ASCII
  characters are **not** `\u`-escaped. In Python this is
  `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`. This is confirmed for
  ASCII-only bodies; non-ASCII (unescaped) handling is **not confirmed**.
- `endpoint` is the request path; `host` is the full `https://…` origin; `method` is the HTTP method.
- `header` is a **fixed five-key subset** — exactly `content-type`, `x-merchant-id`,
  `x-mobile-notification-id`, `x-mobile-os`, `x-request-timestamp` — using the same values the request
  sends. `content-type` is `application/json; charset=utf-8` and is signed (and sent) on **every** request,
  including bodyless GETs. `authorization`, `user-agent` and the rest are **not** in the signed set.
- `body` is present **only when the request has a body**, as the parsed JSON object (not a string); GET
  requests omit the key entirely.
- There is **no secret pepper or salt**. Sign: `SHA-256(canonical)` → RSA-2048 PKCS#1 v1.5 → base64 → the
  `x-request-signature` header.

### Device record → credential set — partly confirmed

Two fields of a camera's record are known:

| Field | Meaning | Certainty |
|---|---|---|
| `data.uid` | the camera's UID | matches the UID the camera gives in a LAN search |
| `data.pid` | the AV password, as returned | **confirmed on one RM5766V2 only** (camera firmware 2.1.3.4), where it is 30 characters long |

On an RM5766V2 with camera firmware 2.0.3.9, `data.pid` has a different length and **does not authenticate**:
the connect succeeds with the authKey derived from it, then the DTLS login gets no answer
(`10-transport-session.md`, "A wrong AV password"). The cause is unknown. `data.pid` may be out of date or
encoded differently for that camera, or it may be right and that firmware's DTLS login may differ. A client
should therefore treat `data.pid` as a **candidate** and test it against the camera.

Not known:

- **Where `data` sits in the response.** With no camera paired the response is `{"devices": []}`, so `data` is
  presumably an object inside each `devices[]` entry, but the nesting is not confirmed.
- What else the record holds, including any account name (`admin` works on the confirmed camera) or another
  password-like field.
- What decides the length of `data.pid`. A client must not assume the 8 characters usual in a pairing QR.

The 30-character value is too short to be RSA-2048 ciphertext, so on that camera the password is not encrypted
to the registered key. Until the rest is known, a client should report the response's **shape, with its values
masked**, and not assume the Pro schema (`result[].info.password`).

Once the AV password is in hand, the authKey role is the same as every other source: the Plus family uses
the **same** authKey derivation, with the same master key, as the Pro family (the `05-provisioning.md` HKDF),
so `derive_authkey(AV password)` yields the camera's authKey (confirmed on an RM5764V2 and an RM5766V2).
As in `06-cloud-credentials-pro.md`, the cloud record does not encode the
security mode, so a client treats the derived authKey as a candidate and falls back to keyless on `-69`.

## The RabbitMQ channel (not needed for credentials)

After login the client opens an AMQP-over-TLS connection to `{eventing host}` and authenticates SASL `PLAIN`
with a short-lived account-scoped JWT. This is live-event/push delivery and carries no credentials; a
credentials client ignores it.

## Not confirmed

- Whether `data.pid` is the AV password on every camera and firmware, and why it fails on camera firmware
  2.0.3.9.
- The structure around `data.uid` and `data.pid`, and the record's other fields.
- What the `token` field encodes (it is not validated — an empty value is accepted — but its meaning,
  static vs per-request, is unknown).
- First-time pairing of a new camera (as with Pro, assumed to be a P2P action at the camera, not an HTTPS
  call).

## Key registration is per-device

The registered public key is stored **per `x-mobile-notification-id`**, not in a single shared account slot.
Each device entry the account trusts has its own key; `GET /api/v1/account` (and every signed request) is
verified against the key registered for the id making the request — signing with that id's key succeeds,
signing with any other key returns `401`. So `PUT /api/v1/account/key/pass` changes **only the caller's own
device entry**: it does not alter another device's key, and a client that uses its own distinct id does not
disturb the app's key or an in-progress app session. The one exception is reusing another client's exact
`x-mobile-notification-id`, which would replace that client's key. A client must still only run against its
own account. (The registered key's only known use is request signing.)
