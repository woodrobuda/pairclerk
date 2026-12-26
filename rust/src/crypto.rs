// Copyright 2026 Roy Woods
use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use base64::Engine;
use hmac::{Hmac, Mac};
use rand::RngCore;
use sha2::{Digest, Sha256};

type HmacSha256 = Hmac<Sha256>;

#[derive(Clone)]
pub struct IdentifierKeys {
    pub encryption_key: [u8; 32],
    pub hmac_key: [u8; 32],
    pub key_id: String,
}

fn decode_key(name: &str) -> Result<[u8; 32], String> {
    let raw = std::env::var(name).unwrap_or_default();
    let raw = raw.trim();
    if raw.is_empty() {
        return Err(format!("{name} is missing"));
    }
    let decoded = base64::engine::general_purpose::STANDARD
        .decode(raw)
        .map_err(|_| format!("{name} is not valid base64"))?;
    if decoded.len() != 32 {
        return Err(format!("{name} must be exactly 32 bytes"));
    }
    let mut out = [0u8; 32];
    out.copy_from_slice(&decoded);
    Ok(out)
}

pub fn load_identifier_keys() -> Result<IdentifierKeys, String> {
    let encryption_key = decode_key("PAIRCLERK_IDENTIFIER_ENCRYPTION_KEY")?;
    let hmac_key = decode_key("PAIRCLERK_IDENTIFIER_HMAC_KEY")?;
    let key_id = std::env::var("PAIRCLERK_IDENTIFIER_KEY_ID")
        .unwrap_or_default()
        .trim()
        .to_string();
    if key_id.is_empty() {
        return Err("PAIRCLERK_IDENTIFIER_KEY_ID is missing".into());
    }
    if encryption_key == hmac_key {
        return Err("Identifier encryption and equality keys must differ".into());
    }
    Ok(IdentifierKeys {
        encryption_key,
        hmac_key,
        key_id,
    })
}

pub fn associated_data(
    tenant: &str,
    source: &str,
    external_id: &str,
    purpose: &str,
    type_code: &str,
    value_form: &str,
) -> Vec<u8> {
    [tenant, source, external_id, purpose, type_code, value_form]
        .join("\u{1f}")
        .into_bytes()
}

pub fn encrypt_identifier(
    plaintext: &str,
    key: &[u8; 32],
    aad: &[u8],
) -> Result<(String, String), String> {
    let cipher = Aes256Gcm::new_from_slice(key).map_err(|e| e.to_string())?;
    let mut nonce_bytes = [0u8; 12];
    rand::thread_rng().fill_bytes(&mut nonce_bytes);
    let nonce = Nonce::from_slice(&nonce_bytes);
    let ciphertext = cipher
        .encrypt(
            nonce,
            Payload {
                msg: plaintext.as_bytes(),
                aad,
            },
        )
        .map_err(|_| "Identifier encryption failed".to_string())?;
    Ok((
        base64::engine::general_purpose::STANDARD.encode(nonce_bytes),
        base64::engine::general_purpose::STANDARD.encode(ciphertext),
    ))
}

pub fn equality_index(
    normalized_key: &str,
    hmac_key: &[u8; 32],
    scope: &str,
) -> Result<String, String> {
    if scope.to_lowercase().contains("partial") {
        return Err("Partial identifier indexes are not created".into());
    }
    let mut mac = <HmacSha256 as Mac>::new_from_slice(hmac_key).map_err(|e| e.to_string())?;
    mac.update(b"equality\x00");
    mac.update(scope.as_bytes());
    mac.update(b"\x00");
    mac.update(normalized_key.as_bytes());
    let digest = hex::encode(mac.finalize().into_bytes());
    let plain = hex::encode(Sha256::digest(normalized_key.as_bytes()));
    if digest == plain {
        return Err("Identifier equality index failed closed".into());
    }
    Ok(digest)
}
