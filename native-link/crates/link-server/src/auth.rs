//! Admin password, browser sessions and attempt limits.

use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use argon2::password_hash::rand_core::OsRng;
use argon2::password_hash::{PasswordHash, PasswordHasher, PasswordVerifier, SaltString};
use argon2::Argon2;

use crate::store::hex;

pub const SESSION_COOKIE: &str = "orbit_link_session";
const SESSION_LIFETIME: Duration = Duration::from_secs(12 * 3600);

pub fn hash_password(password: &str) -> Result<String, String> {
    let salt = SaltString::generate(&mut OsRng);
    Argon2::default()
        .hash_password(password.as_bytes(), &salt)
        .map(|h| h.to_string())
        .map_err(|e| e.to_string())
}

pub fn verify_password(hash: &str, password: &str) -> bool {
    PasswordHash::new(hash).is_ok_and(|parsed| Argon2::default().verify_password(password.as_bytes(), &parsed).is_ok())
}

/// A readable random password, such as `kq7m-3xwp-h9td-r2vb`.
pub fn generate_password() -> String {
    const ALPHABET: &[u8] = b"abcdefghjkmnpqrstuvwxyz23456789";
    let bytes = link_core::keys::random_bytes::<16>();
    let chars: Vec<char> = bytes.iter().map(|b| ALPHABET[(*b as usize) % ALPHABET.len()] as char).collect();
    chars.chunks(4).map(|c| c.iter().collect::<String>()).collect::<Vec<_>>().join("-")
}

#[derive(Default)]
pub struct Sessions {
    tokens: Mutex<HashMap<String, Instant>>,
}

impl Sessions {
    pub fn create(&self) -> String {
        let token = hex(&link_core::keys::random_bytes::<32>());
        let mut tokens = self.tokens.lock().unwrap();
        let now = Instant::now();
        tokens.retain(|_, expires| *expires > now);
        tokens.insert(token.clone(), now + SESSION_LIFETIME);
        token
    }

    pub fn valid(&self, token: &str) -> bool {
        let tokens = self.tokens.lock().unwrap();
        tokens.get(token).is_some_and(|expires| *expires > Instant::now())
    }

    pub fn remove(&self, token: &str) {
        self.tokens.lock().unwrap().remove(token);
    }

    pub fn clear(&self) {
        self.tokens.lock().unwrap().clear();
    }
}

/// Counts attempts per client address and overall within a time window.
pub struct Limiter {
    window: Duration,
    per_client: usize,
    total: usize,
    attempts: Mutex<Vec<(IpAddr, Instant)>>,
}

impl Limiter {
    pub fn new(window: Duration, per_client: usize, total: usize) -> Self {
        Limiter { window, per_client, total, attempts: Mutex::new(Vec::new()) }
    }

    /// Records an attempt; returns false when the client must wait.
    pub fn allow(&self, client: IpAddr) -> bool {
        let mut attempts = self.attempts.lock().unwrap();
        let now = Instant::now();
        attempts.retain(|(_, at)| now.duration_since(*at) < self.window);
        let mine = attempts.iter().filter(|(ip, _)| *ip == client).count();
        if mine >= self.per_client || attempts.len() >= self.total {
            return false;
        }
        attempts.push((client, now));
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn passwords_and_limits() {
        let password = generate_password();
        assert_eq!(password.len(), 19);
        let hash = hash_password(&password).unwrap();
        assert!(verify_password(&hash, &password));
        assert!(!verify_password(&hash, "wrong"));

        let limiter = Limiter::new(Duration::from_secs(60), 2, 3);
        let a: IpAddr = "192.0.2.1".parse().unwrap();
        let b: IpAddr = "192.0.2.2".parse().unwrap();
        assert!(limiter.allow(a) && limiter.allow(a));
        assert!(!limiter.allow(a));
        assert!(limiter.allow(b));
        assert!(!limiter.allow(b), "overall limit");
    }
}
