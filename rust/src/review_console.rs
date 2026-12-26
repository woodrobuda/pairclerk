// Copyright 2026 Roy Woods
use regex::Regex;
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;
use subtle::ConstantTimeEq;

pub const ROLES: [&str; 2] = ["viewer", "reviewer"];

#[derive(Clone, Debug)]
pub struct Reviewer {
    pub actor: String,
    pub role: String,
    pub tenants: BTreeSet<String>,
}

pub fn hash_token(token: &str) -> String {
    hex::encode(Sha256::digest(token.as_bytes()))
}

pub fn new_user_entry(
    actor: &str,
    role: &str,
    tenants: &[String],
) -> Result<(String, String), String> {
    let token = {
        use rand::RngCore;
        let mut bytes = [0u8; 32];
        rand::thread_rng().fill_bytes(&mut bytes);
        base64::Engine::encode(&base64::engine::general_purpose::URL_SAFE_NO_PAD, bytes)
    };
    let entry = format!(
        "{actor}:{role}:{}:{}",
        tenants.join("|"),
        hash_token(&token)
    );
    let re = Regex::new(r"^[A-Za-z0-9._@-]{1,64}:(viewer|reviewer):[A-Za-z0-9._-]{1,128}(?:\|[A-Za-z0-9._-]{1,128})*:[0-9a-f]{64}$").unwrap();
    if !re.is_match(&entry) {
        return Err("actor, role or tenant contains unsupported characters".into());
    }
    Ok((token, entry))
}

pub fn load_reviewers(spec: &str) -> Result<Vec<(String, Reviewer)>, String> {
    let re = Regex::new(r"^(?P<actor>[A-Za-z0-9._@-]{1,64}):(?P<role>viewer|reviewer):(?P<tenants>[A-Za-z0-9._-]{1,128}(?:\|[A-Za-z0-9._-]{1,128})*):(?P<digest>[0-9a-f]{64})$").unwrap();
    let mut out = Vec::new();
    for raw in spec.split([',', '\n']) {
        let item = raw.trim();
        if item.is_empty() || item.starts_with('#') {
            continue;
        }
        let Some(caps) = re.captures(item) else {
            return Err(
                "PAIRCLERK_UI_USERS entries must look like actor:role:tenant[|tenant]:<sha256>"
                    .into(),
            );
        };
        out.push((
            caps["digest"].to_string(),
            Reviewer {
                actor: caps["actor"].to_string(),
                role: caps["role"].to_string(),
                tenants: caps["tenants"].split('|').map(|s| s.to_string()).collect(),
            },
        ));
    }
    Ok(out)
}

pub fn authenticate(entries: &[(String, Reviewer)], token: &str) -> Option<Reviewer> {
    let digest = hash_token(token);
    let mut found = None;
    for (expected, reviewer) in entries {
        if expected.as_bytes().ct_eq(digest.as_bytes()).into() {
            found = Some(reviewer.clone());
        }
    }
    found
}
