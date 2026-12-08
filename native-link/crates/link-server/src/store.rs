//! Persistent server state, saved as JSON in the data directory: networks and
//! their devices. Join codes live in memory only; they last 30 minutes.

use std::collections::HashMap;
use std::net::Ipv4Addr;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

use link_core::keys;
use link_core::proto::{self, CODE_ALPHABET, CODE_LENGTH, CODE_MINUTES};
use serde::{Deserialize, Serialize};

/// Join codes a network may have waiting at once.
const MAX_CODES_PER_NETWORK: usize = 20;
/// Highest usable host number in a /24; `.1` is the server.
const MAX_HOST: u32 = 254;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Device {
    pub id: String,
    pub name: String,
    pub kind: String,
    pub address: Ipv4Addr,
    pub public_key: String,
    pub created: u64,
    /// Day (Unix time rounded down to the day) the device was last connected.
    #[serde(default)]
    pub last_seen: Option<u64>,
    /// Has reached the server over UDP at least once. Devices saved before
    /// this field existed count as connected.
    #[serde(default = "connected_before")]
    pub connected: bool,
}

fn connected_before() -> bool {
    true
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Network {
    pub id: String,
    pub name: String,
    pub created: u64,
    #[serde(default)]
    pub devices: Vec<Device>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct State {
    pub version: u32,
    pub server_private_key: String,
    /// `host:port` devices connect to.
    #[serde(default)]
    pub public_host: Option<String>,
    #[serde(default)]
    pub admin_hash: Option<String>,
    #[serde(default)]
    pub networks: Vec<Network>,
}

struct Code {
    network: String,
    expires: u64,
}

pub struct Store {
    path: PathBuf,
    pub state: State,
    codes: HashMap<String, Code>,
    pub max_devices: usize,
}

pub fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_secs())
}

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

pub fn constant_time_eq(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

impl Store {
    /// Loads the state, creating the server's key on first start.
    pub fn open(dir: &Path, max_devices: usize) -> Result<Store, String> {
        std::fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
        let path = dir.join("state.json");
        let state = match link_core::state::load::<serde_json::Value>(&path)? {
            Some(value) if value.get("version").and_then(|v| v.as_u64()) == Some(1) => {
                // Orbit Link 0.1 devices worked differently and must join again;
                // the server keeps its key, address and password.
                eprintln!("Orbit Link 0.1 data found: kept the server key, address and password; devices must join again.");
                let text = |name: &str| value.get(name).and_then(|v| v.as_str()).map(str::to_string);
                State {
                    version: 2,
                    server_private_key: text("server_private_key").ok_or("the 0.1 data has no server key")?,
                    public_host: text("public_host").map(|h| match h.rsplit_once(':') {
                        Some((host, "51820")) => format!("{host}:{}", proto::SERVER_PORT),
                        _ => h,
                    }),
                    admin_hash: text("admin_hash"),
                    networks: Vec::new(),
                }
            }
            Some(value) => serde_json::from_value(value).map_err(|e| format!("{} is damaged: {e}", path.display()))?,
            None => State {
                version: 2,
                server_private_key: keys::generate().0,
                public_host: None,
                admin_hash: None,
                networks: Vec::new(),
            },
        };
        let store = Store { path, state, codes: HashMap::new(), max_devices: max_devices.clamp(2, MAX_HOST as usize - 1) };
        store.save()?;
        Ok(store)
    }

    pub fn save(&self) -> Result<(), String> {
        link_core::state::save(&self.path, &self.state)
    }

    pub fn server_public_key(&self) -> String {
        keys::public_of(&self.state.server_private_key).unwrap_or_default()
    }

    pub fn network(&self, id: &str) -> Option<&Network> {
        self.state.networks.iter().find(|n| n.id == id)
    }

    fn network_mut(&mut self, id: &str) -> Option<&mut Network> {
        self.state.networks.iter_mut().find(|n| n.id == id)
    }

    pub fn create_network(&mut self, name: &str) -> Result<String, String> {
        let id = hex(&keys::random_bytes::<8>());
        self.state.networks.push(Network { id: id.clone(), name: proto::clean_name(name, "Home"), created: now(), devices: Vec::new() });
        self.save()?;
        Ok(id)
    }

    pub fn rename_network(&mut self, id: &str, name: &str) -> Result<(), String> {
        let network = self.network_mut(id).ok_or("no such network")?;
        network.name = proto::clean_name(name, &network.name.clone());
        self.save()
    }

    /// Deletes a network; returns the keys of its devices.
    pub fn delete_network(&mut self, id: &str) -> Result<Vec<String>, String> {
        let index = self.state.networks.iter().position(|n| n.id == id).ok_or("no such network")?;
        let network = self.state.networks.remove(index);
        self.codes.retain(|_, code| code.network != id);
        self.save()?;
        Ok(network.devices.into_iter().map(|d| d.public_key).collect())
    }

    /// A new one-time join code for a network, with its lifetime in seconds.
    pub fn new_code(&mut self, network: &str) -> Result<(String, u64), String> {
        if self.network(network).is_none() {
            return Err("no such network".into());
        }
        let now = now();
        self.codes.retain(|_, code| code.expires > now);
        if self.codes.values().filter(|c| c.network == network).count() >= MAX_CODES_PER_NETWORK {
            return Err("Too many codes are waiting. Use one or wait for them to expire.".into());
        }
        let code: String = keys::random_bytes::<CODE_LENGTH>()
            .iter()
            .map(|b| CODE_ALPHABET[(*b as usize) % CODE_ALPHABET.len()] as char)
            .collect();
        let lifetime = CODE_MINUTES * 60;
        self.codes.insert(code.clone(), Code { network: network.to_string(), expires: now + lifetime });
        Ok((code, lifetime))
    }

    /// Uses up a code; returns its network.
    pub fn redeem(&mut self, code: &str) -> Option<String> {
        let wanted = proto::normalize_code(code);
        let now = now();
        let found = self
            .codes
            .iter()
            .find(|(candidate, c)| c.expires > now && constant_time_eq(candidate.as_bytes(), wanted.as_bytes()))
            .map(|(candidate, _)| candidate.clone())?;
        self.codes.remove(&found).map(|c| c.network)
    }

    /// Where a key is: (network index, device index).
    pub fn locate(&self, key: &str) -> Option<(usize, usize)> {
        self.state.networks.iter().enumerate().find_map(|(n, network)| {
            network.devices.iter().position(|d| d.public_key == key).map(|d| (n, d))
        })
    }

    pub fn device_by_key(&self, key: &str) -> Option<(&Network, &Device)> {
        let (n, d) = self.locate(key)?;
        let network = &self.state.networks[n];
        Some((network, &network.devices[d]))
    }

    pub fn device_by_id(&self, id: &str) -> Option<(&Network, &Device)> {
        self.state
            .networks
            .iter()
            .find_map(|n| n.devices.iter().find(|d| d.id == id).map(|d| (n, d)))
    }

    pub fn add_device(&mut self, network: &str, name: &str, kind: &str, public_key: &str) -> Result<Device, String> {
        if keys::parse_public(public_key).is_err() {
            return Err("invalid public key".into());
        }
        if self.locate(public_key).is_some() {
            return Err("This device is already in a network.".into());
        }
        let max_devices = self.max_devices;
        let network = self.network_mut(network).ok_or("The network no longer exists.")?;
        if network.devices.len() >= max_devices {
            return Err(format!("This network is full ({max_devices} devices)."));
        }
        let base = u32::from(proto::NETWORK);
        let address = (2..=MAX_HOST)
            .map(|host| Ipv4Addr::from(base + host))
            .find(|address| network.devices.iter().all(|d| d.address != *address))
            .ok_or("This network is full.")?;
        let fallback = proto::kind_label(kind);
        let device = Device {
            id: hex(&keys::random_bytes::<6>()),
            name: proto::clean_name(name, fallback),
            kind: kind.to_string(),
            address,
            public_key: public_key.to_string(),
            created: now(),
            last_seen: Some(now() / 86400 * 86400),
            connected: false,
        };
        network.devices.push(device.clone());
        self.save()?;
        Ok(device)
    }

    /// Removes a device; returns its network id and key.
    pub fn remove_device(&mut self, key: &str) -> Result<(String, String), String> {
        let (n, d) = self.locate(key).ok_or("no such device")?;
        let device = self.state.networks[n].devices.remove(d);
        let network = self.state.networks[n].id.clone();
        self.save()?;
        Ok((network, device.public_key))
    }

    pub fn rename_device(&mut self, key: &str, name: &str) -> Result<String, String> {
        let (n, d) = self.locate(key).ok_or("no such device")?;
        let device = &mut self.state.networks[n].devices[d];
        device.name = proto::clean_name(name, &device.name.clone());
        let network = self.state.networks[n].id.clone();
        self.save()?;
        Ok(network)
    }

    /// Notes that a device is connected. Saves at most once a day per device.
    pub fn touch(&mut self, key: &str) {
        let today = now() / 86400 * 86400;
        let Some((n, d)) = self.locate(key) else { return };
        let device = &mut self.state.networks[n].devices[d];
        if device.last_seen != Some(today) || !device.connected {
            device.last_seen = Some(today);
            device.connected = true;
            let _ = self.save();
        }
    }

    /// Deletes networks none of whose devices connected for `days`.
    pub fn prune(&mut self, days: u64) -> Vec<String> {
        let cutoff = now().saturating_sub(days * 86400);
        let (stale, kept): (Vec<Network>, Vec<Network>) = std::mem::take(&mut self.state.networks)
            .into_iter()
            .partition(|n| n.created < cutoff && n.devices.iter().all(|d| d.last_seen.unwrap_or(d.created) < cutoff));
        self.state.networks = kept;
        if !stale.is_empty() {
            let _ = self.save();
        }
        stale.into_iter().map(|n| n.id).collect()
    }

    /// Deletes networks older than `hours` that no device ever connected to,
    /// so networks made and abandoned (or made in bulk) don't fill the server.
    pub fn prune_unused(&mut self, hours: u64) -> Vec<String> {
        let cutoff = now().saturating_sub(hours * 3600);
        let (stale, kept): (Vec<Network>, Vec<Network>) = std::mem::take(&mut self.state.networks)
            .into_iter()
            .partition(|n| n.created < cutoff && !n.devices.iter().any(|d| d.connected));
        self.state.networks = kept;
        if !stale.is_empty() {
            let _ = self.save();
        }
        stale.into_iter().map(|n| n.id).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!("orbit-link-test-{}", hex(&keys::random_bytes::<6>())));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn unused_networks_are_pruned_and_used_ones_kept() {
        let dir = temp_dir();
        let mut store = Store::open(&dir, 3).unwrap();
        let unused = store.create_network("Unused").unwrap();
        let used = store.create_network("Used").unwrap();
        let (unused_key, used_key) = (keys::generate().1, keys::generate().1);
        store.add_device(&unused, "PS5", "ps5", &unused_key).unwrap();
        store.add_device(&used, "PS5", "ps5", &used_key).unwrap();
        store.touch(&used_key);
        for network in &mut store.state.networks {
            network.created -= 2 * 3600;
        }
        assert_eq!(store.prune_unused(24), Vec::<String>::new());
        assert_eq!(store.prune_unused(1), vec![unused]);
        assert_eq!(store.state.networks.len(), 1);
        // Devices saved before the field existed count as connected.
        let old: Device = serde_json::from_str(
            r#"{"id":"a","name":"PS5","kind":"ps5","address":"10.77.0.2","public_key":"k","created":1}"#,
        )
        .unwrap();
        assert!(old.connected);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn networks_codes_and_devices() {
        let dir = temp_dir();
        let mut store = Store::open(&dir, 3).unwrap();
        let home = store.create_network("  Home ").unwrap();
        let (code, lifetime) = store.new_code(&home).unwrap();
        assert_eq!(lifetime, 30 * 60);
        assert_eq!(store.redeem("WRONG-CODE"), None);
        assert_eq!(store.redeem(&proto::format_code(&code).to_lowercase()).as_deref(), Some(home.as_str()));
        assert_eq!(store.redeem(&code), None, "codes work once");

        let (_, ps5_key) = keys::generate();
        let ps5 = store.add_device(&home, "", "ps5", &ps5_key).unwrap();
        assert_eq!((ps5.address, ps5.name.as_str()), (Ipv4Addr::new(10, 77, 0, 2), "PS5"));
        assert!(store.add_device(&home, "again", "ps5", &ps5_key).is_err(), "one network per key");
        let mac = store.add_device(&home, "Mac", "computer", &keys::generate().1).unwrap();
        assert_eq!(mac.address, Ipv4Addr::new(10, 77, 0, 3));
        store.add_device(&home, "Third", "computer", &keys::generate().1).unwrap();
        assert!(store.add_device(&home, "Fourth", "computer", &keys::generate().1).unwrap_err().contains("full"));

        assert_eq!(store.remove_device(&ps5_key).unwrap().0, home);
        let other = store.create_network("Other").unwrap();
        assert_eq!(store.add_device(&other, "PS5", "ps5", &ps5_key).unwrap().address, Ipv4Addr::new(10, 77, 0, 2));
        let reopened = Store::open(&dir, 3).unwrap();
        assert_eq!(reopened.state.networks.len(), 2);
        assert_eq!(reopened.device_by_key(&mac.public_key).unwrap().0.name, "Home");
        std::fs::remove_dir_all(dir).ok();
    }

    #[test]
    fn migrates_version_one_state() {
        let dir = temp_dir();
        let key = keys::generate().0;
        let old = format!(r#"{{"version":1,"server_private_key":"{key}","network":"10.77.0.0","prefix":24,
            "public_host":"link.example.com:51820","admin_hash":"h","devices":[{{"id":"x"}}]}}"#);
        std::fs::write(dir.join("state.json"), old).unwrap();
        let store = Store::open(&dir, 50).unwrap();
        assert_eq!(store.state.version, 2);
        assert_eq!(store.state.server_private_key, key);
        assert_eq!(store.state.public_host.as_deref(), Some("link.example.com:41700"));
        assert_eq!(store.state.admin_hash.as_deref(), Some("h"));
        assert!(store.state.networks.is_empty());
        std::fs::remove_dir_all(dir).ok();
    }
}
