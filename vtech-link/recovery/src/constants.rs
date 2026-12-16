//! App-wide constants of the camera family, matching the kit's reference client
//! (`docs/vtech-lan-kit/client/vtech_provision.py`). They live in code only; the docs name them but never
//! print the values.

/// The AV password of an unprovisioned camera, and the only one pairing mode accepts.
pub const FACTORY_PASSWORD: &str = "26801544";

/// The HKDF salt of the authKey derivation.
pub const HKDF_MASTER_KEY: [u8; 16] = [
    0x45, 0xc9, 0xd8, 0x78, 0x5a, 0x85, 0x6d, 0x4e, 0xe1, 0x24, 0x7d, 0x91, 0xe0, 0x94, 0x17, 0x5c,
];

/// The authKey's base62 alphabet.
pub const BASE62: &[u8; 62] = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";

/// The two AES-128 keys of the SoftAP WPA2 key derivation.
pub const SOFTAP_KEY_A: [u8; 16] = [
    0x09, 0x01, 0xff, 0x53, 0x66, 0x84, 0x3a, 0x62, 0x17, 0x90, 0xbc, 0xbb, 0xcc, 0xae, 0x2c, 0xf0,
];
pub const SOFTAP_KEY_B: [u8; 16] = [
    0x19, 0x51, 0xad, 0x96, 0xdc, 0x52, 0x7a, 0x88, 0x98, 0x2f, 0xea, 0xb0, 0x08, 0x33, 0x55, 0x86,
];
