//! Values derived from a password or a BSSID, and the SETPASSWORD payload.

use aes::Aes128;
use aes::cipher::BlockCipherEncrypt;
use hmac::{Hmac, KeyInit as _, Mac};
use sha2::Sha256;

use crate::constants::{BASE62, HKDF_MASTER_KEY, SOFTAP_KEY_A, SOFTAP_KEY_B};

/// The longest AV password SETPASSWORD carries: a 32-byte field, NUL-terminated.
pub const MAX_PASSWORD: usize = 31;

/// `authKey = base62_8(HKDF-SHA256(salt = master key, ikm = password))` (kit `05-provisioning.md`).
pub fn derive_authkey(password: &str) -> String {
    let prk = hmac_sha256(&HKDF_MASTER_KEY, password.as_bytes());
    let okm = hmac_sha256(&prk, &[1]);
    okm.iter()
        .take(8)
        .filter_map(|b| BASE62.get(usize::from(*b) % 62).copied().map(char::from))
        .collect()
}

fn hmac_sha256(key: &[u8], data: &[u8]) -> [u8; 32] {
    // HMAC takes a key of any length, so `new_from_slice` cannot fail.
    let mut mac = <Hmac<Sha256>>::new_from_slice(key).unwrap_or_else(|_| unreachable!());
    mac.update(data);
    mac.finalize().into_bytes().into()
}

/// The camera's SoftAP WPA2 key from its BSSID (`aa:bb:cc:dd:ee:ff`, any case; kit `07-wifi-pairing.md` §3).
pub fn softap_psk(bssid: &str) -> Result<String, String> {
    let b = bssid.as_bytes();
    let well_formed = b.len() == 17
        && b.iter().enumerate().all(|(i, c)| {
            if i % 3 == 2 {
                *c == b':'
            } else {
                c.is_ascii_hexdigit()
            }
        });
    if !well_formed {
        return Err(format!("not a BSSID (aa:bb:cc:dd:ee:ff): {bssid}"));
    }
    let mut input = [0u8; 18];
    for (d, s) in input.iter_mut().zip(bssid.to_ascii_uppercase().bytes()) {
        *d = s;
    }
    let a = Aes128::new(&SOFTAP_KEY_A.into());
    let mut c0 = [0u8; 16];
    c0.copy_from_slice(&input[..16]);
    encrypt(&a, &mut c0);
    let mut c1 = c0;
    c1[0] = input[16] ^ c0[0];
    c1[1] = input[17] ^ c0[1];
    encrypt(&a, &mut c1);
    let mut fin = [0u8; 16];
    for (f, (x, y)) in fin.iter_mut().zip(c0.iter().zip(c1.iter())) {
        *f = x ^ y;
    }
    encrypt(&Aes128::new(&SOFTAP_KEY_B.into()), &mut fin);
    // Each byte in hex without padding, as the camera formats it.
    Ok(fin.iter().take(8).map(|b| format!("{b:x}")).collect())
}

fn encrypt(cipher: &Aes128, block: &mut [u8; 16]) {
    cipher.encrypt_block(block.into());
}

/// Whether `password` can be set with SETPASSWORD.
pub fn check_password(password: &str) -> Result<(), String> {
    if password.is_empty() {
        return Err("the password is empty".into());
    }
    if password.len() > MAX_PASSWORD {
        return Err(format!("the password is longer than {MAX_PASSWORD} bytes"));
    }
    if password.bytes().any(|b| !(0x20..0x7f).contains(&b)) {
        return Err("the password must be printable ASCII".into());
    }
    Ok(())
}

/// The 64-byte `0x332` SETPASSWORD payload: `old` and `new`, each NUL-padded to 32 bytes.
pub fn setpassword(old: &str, new: &str) -> [u8; 64] {
    let mut p = [0u8; 64];
    for (d, s) in p.iter_mut().zip(old.bytes().take(MAX_PASSWORD)) {
        *d = s;
    }
    for (d, s) in p.iter_mut().skip(32).zip(new.bytes().take(MAX_PASSWORD)) {
        *d = s;
    }
    p
}

#[cfg(test)]
mod tests {
    use super::*;

    // Vectors from the kit's reference client (`vtech_provision.py`), on synthetic inputs.
    #[test]
    fn authkey_matches_the_kit() {
        assert_eq!(derive_authkey("test-password-1"), "I46shU8z");
    }

    #[test]
    fn softap_psk_matches_the_kit() {
        assert_eq!(softap_psk("02:11:22:33:AB:12").unwrap(), "5b2c5ad47439e36d");
        assert_eq!(softap_psk("02:11:22:33:ab:12").unwrap(), "5b2c5ad47439e36d");
        assert!(softap_psk("02:11:22:33:ab").is_err());
        assert!(softap_psk("02-11-22-33-ab-12").is_err());
    }

    #[test]
    fn setpassword_layout() {
        let p = setpassword("old", "new");
        assert_eq!(&p[..4], b"old\0");
        assert_eq!(&p[32..36], b"new\0");
        assert!(check_password("").is_err());
        assert!(check_password("tab\there").is_err());
        assert!(check_password(&"x".repeat(32)).is_err());
        assert!(check_password(&"x".repeat(31)).is_ok());
    }
}
