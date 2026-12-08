//! The coordination hub. Every device keeps one encrypted session with the
//! server. Through it the hub:
//!
//! - tells each device about the other devices in its network and where they
//!   might be reached (the address the hub sees, plus what they report);
//! - passes small hole-punching messages between devices of one network;
//! - relays device-to-device packets when the server offers a relay.
//!
//! Device-to-device traffic is encrypted end to end; the hub cannot read it.
//! The hub runs on its own thread and owns all sessions.

use std::collections::HashMap;
use std::io::ErrorKind;
use std::net::{Ipv4Addr, SocketAddr, UdpSocket};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use boringtun::noise::handshake::parse_handshake_anon;
use boringtun::noise::rate_limiter::RateLimiter;
use boringtun::noise::{Packet, Tunn, TunnResult};
use boringtun::x25519::{PublicKey, StaticSecret};
use link_core::proto::{
    self, decode_frame, encode_frame, Frame, PathReport, PeerInfo, ToDevice, ToServer, HUB, MAX_SIGNAL,
};

use crate::store::Store;

const BUFFER_SIZE: usize = 65536 + 256;
const HANDSHAKE_RATE_LIMIT: u64 = 100;
/// A device is online while its last hello is this recent.
pub const ONLINE_WINDOW: Duration = Duration::from_secs(60);
/// Sessions with no valid packet for this long are dropped.
const SESSION_IDLE: Duration = Duration::from_secs(600);
const MAX_LOCALS: usize = 8;
/// Hole-punching messages a device may send per second through the server.
const SIGNALS_PER_SECOND: f64 = 20.0;

pub struct HubConfig {
    /// Relay traffic when devices cannot connect directly.
    pub relay: bool,
    /// Relay speed limit per device in bytes per second; 0 for none.
    pub relay_bytes_per_second: u64,
}

pub enum HubCommand {
    /// Devices or names in this network changed: send everyone fresh lists.
    NetworkChanged(String),
    /// A device was removed: tell it, end its session and tell the others.
    Removed { key: String, network: String },
}

/// What the dashboard shows about a connected device.
#[derive(Clone, Debug, Default)]
pub struct Live {
    pub endpoint: Option<SocketAddr>,
    pub online: bool,
    pub last_hello: Option<Duration>,
    pub version: Option<String>,
    pub paths: Vec<PathReport>,
    pub relayed_bytes: u64,
}

struct Bucket {
    tokens: f64,
    rate: f64,
    burst: f64,
    last: Instant,
}

impl Bucket {
    fn new(rate: f64) -> Bucket {
        Bucket { tokens: rate, rate, burst: rate, last: Instant::now() }
    }

    fn take(&mut self, amount: f64) -> bool {
        let now = Instant::now();
        self.tokens = (self.tokens + (now - self.last).as_secs_f64() * self.rate).min(self.burst);
        self.last = now;
        if self.tokens >= amount {
            self.tokens -= amount;
            return true;
        }
        false
    }
}

struct Session {
    key_text: String,
    network: String,
    address: Ipv4Addr,
    tunn: Tunn,
    slot: u32,
    endpoint: Option<SocketAddr>,
    last_valid: Instant,
    last_hello: Option<Instant>,
    locals: Vec<SocketAddr>,
    version: Option<String>,
    paths: Vec<PathReport>,
    /// The candidate list other devices last received for this one.
    advertised: Vec<SocketAddr>,
    signals: Bucket,
    relay: Option<Bucket>,
    relayed_bytes: u64,
    last_invite: Option<(u32, String, u64)>,
}

impl Session {
    fn online(&self, now: Instant) -> bool {
        self.last_hello.is_some_and(|t| now - t < ONLINE_WINDOW)
    }

    fn candidates(&self) -> Vec<SocketAddr> {
        let mut candidates: Vec<SocketAddr> = self.endpoint.into_iter().collect();
        for local in &self.locals {
            if !candidates.contains(local) {
                candidates.push(*local);
            }
        }
        candidates
    }
}

pub struct Hub {
    socket: UdpSocket,
    store: Arc<Mutex<Store>>,
    config: HubConfig,
    secret: StaticSecret,
    public: PublicKey,
    commands: Mutex<Vec<HubCommand>>,
    live: Mutex<HashMap<String, Live>>,
}

struct Inner {
    limiter: Arc<RateLimiter>,
    sessions: HashMap<[u8; 32], Session>,
    by_slot: HashMap<u32, [u8; 32]>,
    next_slot: u32,
    scratch: Vec<u8>,
}

impl Hub {
    pub fn bind(address: SocketAddr, secret: StaticSecret, store: Arc<Mutex<Store>>, config: HubConfig) -> std::io::Result<Arc<Hub>> {
        let socket = UdpSocket::bind(address)?;
        socket.set_read_timeout(Some(Duration::from_millis(100)))?;
        link_core::net::set_buffers(&socket, 8 * 1024 * 1024);
        let public = PublicKey::from(&secret);
        Ok(Arc::new(Hub {
            socket,
            store,
            config,
            secret,
            public,
            commands: Mutex::new(Vec::new()),
            live: Mutex::new(HashMap::new()),
        }))
    }

    pub fn relay(&self) -> bool {
        self.config.relay
    }

    pub fn command(&self, command: HubCommand) {
        self.commands.lock().unwrap().push(command);
    }

    /// Connected devices by public key.
    pub fn live(&self) -> HashMap<String, Live> {
        self.live.lock().unwrap().clone()
    }

    /// Runs the packet loop forever. Call from a dedicated thread.
    pub fn run(&self) {
        let mut inner = Inner {
            limiter: Arc::new(RateLimiter::new(&self.public, HANDSHAKE_RATE_LIMIT)),
            sessions: HashMap::new(),
            by_slot: HashMap::new(),
            next_slot: 1,
            scratch: vec![0u8; BUFFER_SIZE],
        };
        let mut datagram = vec![0u8; BUFFER_SIZE];
        let mut last_timers = Instant::now();
        let mut last_second = Instant::now();
        loop {
            match self.socket.recv_from(&mut datagram) {
                Ok((n, from)) => self.on_datagram(&mut inner, &datagram[..n], from),
                Err(e) if matches!(e.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut | ErrorKind::Interrupted) => {}
                Err(e) => {
                    eprintln!("hub: receive failed: {e}");
                    std::thread::sleep(Duration::from_millis(100));
                }
            }
            let commands: Vec<HubCommand> = std::mem::take(&mut *self.commands.lock().unwrap());
            for command in commands {
                self.on_command(&mut inner, command);
            }
            let now = Instant::now();
            if now - last_timers >= Duration::from_millis(250) {
                last_timers = now;
                self.timers(&mut inner);
            }
            if now - last_second >= Duration::from_secs(1) {
                last_second = now;
                inner.limiter.reset_count();
                self.publish(&inner, now);
            }
        }
    }

    fn on_datagram(&self, inner: &mut Inner, data: &[u8], from: SocketAddr) {
        let Some(key) = self.session_for(inner, data, from) else { return };
        let mut frames = Vec::new();
        let Inner { sessions, scratch, .. } = inner;
        let Some(session) = sessions.get_mut(&key) else { return };
        let mut input = data;
        let mut valid = false;
        loop {
            match session.tunn.decapsulate(Some(from.ip()), input, scratch) {
                TunnResult::WriteToNetwork(reply) => {
                    valid = true;
                    let _ = self.socket.send_to(reply, from);
                    input = &[];
                }
                TunnResult::WriteToTunnelV4(packet, _) => {
                    valid = true;
                    frames.push(packet.to_vec());
                    break;
                }
                TunnResult::Done => {
                    valid |= !input.is_empty();
                    break;
                }
                _ => break,
            }
        }
        if !valid {
            return;
        }
        session.last_valid = Instant::now();
        // Devices change networks at any time; the newest address wins.
        session.endpoint = Some(from);
        for frame in frames {
            self.on_frame(inner, key, &frame);
        }
    }

    /// Finds or creates the session a WireGuard message belongs to.
    fn session_for(&self, inner: &mut Inner, data: &[u8], from: SocketAddr) -> Option<[u8; 32]> {
        match Tunn::parse_incoming_packet(data).ok()? {
            Packet::HandshakeInit(init) => {
                // Cheap checks first (the MAC only someone who knows the
                // server's public key can make, and the rate limit) before the
                // costly key exchange; under load, ask for a cookie.
                match inner.limiter.verify_packet(Some(from.ip()), data, &mut inner.scratch) {
                    Ok(_) => {}
                    Err(TunnResult::WriteToNetwork(cookie)) => {
                        let _ = self.socket.send_to(cookie, from);
                        return None;
                    }
                    Err(_) => return None,
                }
                let half = parse_handshake_anon(&self.secret, &self.public, &init).ok()?;
                let key = half.peer_static_public;
                if !inner.sessions.contains_key(&key) {
                    self.open_session(inner, key)?;
                }
                Some(key)
            }
            Packet::HandshakeResponse(p) => inner.by_slot.get(&(p.receiver_idx >> 8)).copied(),
            Packet::PacketCookieReply(p) => inner.by_slot.get(&(p.receiver_idx >> 8)).copied(),
            Packet::PacketData(p) => inner.by_slot.get(&(p.receiver_idx >> 8)).copied(),
        }
    }

    /// Only devices that joined a network get a session.
    fn open_session(&self, inner: &mut Inner, key: [u8; 32]) -> Option<()> {
        let key_text = proto::key_to_text(&key);
        let (network, address) = {
            let store = self.store.lock().unwrap();
            let (network, device) = store.device_by_key(&key_text)?;
            (network.id.clone(), device.address)
        };
        let slot = inner.next_slot;
        inner.next_slot = (inner.next_slot % 0x00ff_fffe) + 1;
        let relay = (self.config.relay && self.config.relay_bytes_per_second > 0)
            .then(|| Bucket::new(self.config.relay_bytes_per_second as f64));
        let tunn = Tunn::new(self.secret.clone(), PublicKey::from(key), None, None, slot, Some(inner.limiter.clone()));
        inner.by_slot.insert(slot, key);
        inner.sessions.insert(
            key,
            Session {
                key_text,
                network,
                address,
                tunn,
                slot,
                endpoint: None,
                last_valid: Instant::now(),
                last_hello: None,
                locals: Vec::new(),
                version: None,
                paths: Vec::new(),
                advertised: Vec::new(),
                signals: Bucket::new(SIGNALS_PER_SECOND),
                relay,
                relayed_bytes: 0,
                last_invite: None,
            },
        );
        Some(())
    }

    fn close_session(&self, inner: &mut Inner, key: &[u8; 32]) {
        if let Some(session) = inner.sessions.remove(key) {
            inner.by_slot.remove(&session.slot);
        }
    }

    /// Encrypts a frame for a device and sends it to where it was last seen.
    fn send(&self, inner: &mut Inner, key: &[u8; 32], frame: &Frame) {
        let Inner { sessions, scratch, .. } = inner;
        let Some(session) = sessions.get_mut(key) else { return };
        let Some(endpoint) = session.endpoint else { return };
        let packet = encode_frame(HUB, session.address, frame);
        if scratch.len() < packet.len() + 148 {
            scratch.resize(packet.len() + 148, 0);
        }
        if let TunnResult::WriteToNetwork(data) = session.tunn.encapsulate(&packet, scratch) {
            let _ = self.socket.send_to(data, endpoint);
        }
    }

    fn send_message(&self, inner: &mut Inner, key: &[u8; 32], message: &ToDevice) {
        if let Ok(json) = serde_json::to_vec(message) {
            self.send(inner, key, &Frame::Control(&json));
        }
    }

    fn on_frame(&self, inner: &mut Inner, key: [u8; 32], packet: &[u8]) {
        match decode_frame(packet) {
            Some((_, Frame::Control(json))) => {
                if let Ok(message) = serde_json::from_slice::<ToServer>(json) {
                    self.on_control(inner, key, message);
                }
            }
            Some((_, Frame::Relay { peer, payload })) => self.relay_packet(inner, key, peer, payload),
            None => {}
        }
    }

    fn on_control(&self, inner: &mut Inner, key: [u8; 32], message: ToServer) {
        let now = Instant::now();
        match message {
            ToServer::Hello { version, candidates, paths } => {
                let Some(session) = inner.sessions.get_mut(&key) else { return };
                session.locals = candidates.into_iter().filter(SocketAddr::is_ipv4).take(MAX_LOCALS).collect();
                session.version = Some(version.chars().take(32).collect());
                session.paths = paths.into_iter().take(256).collect();
                // Coming back online is news to the others, like a new address.
                let changed = !session.online(now) || session.candidates() != session.advertised;
                session.last_hello = Some(now);
                let key_text = session.key_text.clone();
                self.store.lock().unwrap().touch(&key_text);
                self.send_lists(inner, &key);
                if changed {
                    self.advertise(inner, &key);
                }
            }
            ToServer::Invite { id } => {
                let Some(session) = inner.sessions.get(&key) else { return };
                let reply = match &session.last_invite {
                    // A repeated request (the answer was lost) gets the same code.
                    Some((last, code, expires)) if *last == id => Ok((code.clone(), *expires)),
                    _ => {
                        let network = session.network.clone();
                        self.store.lock().unwrap().new_code(&network).map(|(code, lifetime)| (code, lifetime))
                    }
                };
                let message = match reply {
                    Ok((code, expires_in)) => {
                        if let Some(session) = inner.sessions.get_mut(&key) {
                            session.last_invite = Some((id, code.clone(), expires_in));
                        }
                        ToDevice::Reply { id, code: Some(code), expires_in: Some(expires_in), error: None }
                    }
                    Err(error) => ToDevice::Reply { id, code: None, expires_in: None, error: Some(error) },
                };
                self.send_message(inner, &key, &message);
            }
            ToServer::Remove { id, key: target } => {
                let result = self.member_action(inner, &key, &target, |store| store.remove_device(&target).map(|_| ()));
                let reply = ToDevice::Reply { id, code: None, expires_in: None, error: result.clone().err() };
                self.send_message(inner, &key, &reply);
                if result.is_ok() {
                    let network = inner.sessions.get(&key).map(|s| s.network.clone()).unwrap_or_default();
                    self.on_command(inner, HubCommand::Removed { key: target, network });
                }
            }
            ToServer::Rename { id, key: target, name } => {
                let result = self.member_action(inner, &key, &target, |store| store.rename_device(&target, &name).map(|_| ()));
                let reply = ToDevice::Reply { id, code: None, expires_in: None, error: result.clone().err() };
                self.send_message(inner, &key, &reply);
                if result.is_ok() {
                    let network = inner.sessions.get(&key).map(|s| s.network.clone()).unwrap_or_default();
                    self.on_command(inner, HubCommand::NetworkChanged(network));
                }
            }
        }
    }

    /// Runs a change on another device of the requester's own network.
    fn member_action(
        &self,
        inner: &Inner,
        requester: &[u8; 32],
        target: &str,
        action: impl FnOnce(&mut Store) -> Result<(), String>,
    ) -> Result<(), String> {
        let network = inner.sessions.get(requester).map(|s| s.network.clone()).ok_or("not connected")?;
        let mut store = self.store.lock().unwrap();
        match store.device_by_key(target) {
            Some((n, _)) if n.id == network => action(&mut store),
            _ => Err("That device is not in your network.".into()),
        }
    }

    /// Sends a device its own details and one message per other device.
    fn send_lists(&self, inner: &mut Inner, key: &[u8; 32]) {
        let now = Instant::now();
        let Some(session) = inner.sessions.get(key) else { return };
        let messages = {
            let store = self.store.lock().unwrap();
            let Some((network, device)) = store.device_by_key(&session.key_text) else { return };
            let mut messages = vec![ToDevice::Me {
                name: device.name.clone(),
                address: device.address,
                network: network.name.clone(),
                endpoint: session.endpoint,
                relay: self.config.relay,
            }];
            for other in network.devices.iter().filter(|d| d.public_key != session.key_text) {
                messages.push(ToDevice::Peer(peer_info(other, inner, now)));
            }
            messages
        };
        for message in messages {
            self.send_message(inner, key, &message);
        }
    }

    /// Tells the other online devices of a network where to find this one.
    fn advertise(&self, inner: &mut Inner, key: &[u8; 32]) {
        let now = Instant::now();
        let Some(session) = inner.sessions.get_mut(key) else { return };
        session.advertised = session.candidates();
        let (network_id, key_text) = (session.network.clone(), session.key_text.clone());
        let message = {
            let store = self.store.lock().unwrap();
            let Some((_, device)) = store.device_by_key(&key_text) else { return };
            ToDevice::Peer(peer_info(device, inner, now))
        };
        let others: Vec<[u8; 32]> = inner
            .sessions
            .iter()
            .filter(|(k, s)| *k != key && s.network == network_id && s.online(now))
            .map(|(k, _)| *k)
            .collect();
        for other in others {
            self.send_message(inner, &other, &message);
        }
    }

    fn relay_packet(&self, inner: &mut Inner, from: [u8; 32], to: [u8; 32], payload: &[u8]) {
        let Some(sender) = inner.sessions.get_mut(&from) else { return };
        let network = sender.network.clone();
        let signal = link_core::disco::is_disco(payload) && payload.len() <= MAX_SIGNAL;
        if signal {
            if !sender.signals.take(1.0) {
                return;
            }
        } else {
            if !self.config.relay {
                return;
            }
            if let Some(bucket) = sender.relay.as_mut() {
                if !bucket.take(payload.len() as f64) {
                    return;
                }
            }
            sender.relayed_bytes += payload.len() as u64;
        }
        match inner.sessions.get(&to) {
            Some(receiver) if receiver.network == network => {}
            _ => return, // devices only reach their own network
        }
        self.send(inner, &to, &Frame::Relay { peer: from, payload });
    }

    fn on_command(&self, inner: &mut Inner, command: HubCommand) {
        match command {
            HubCommand::NetworkChanged(network) => {
                let members: Vec<[u8; 32]> =
                    inner.sessions.iter().filter(|(_, s)| s.network == network).map(|(k, _)| *k).collect();
                for key in members {
                    self.send_lists(inner, &key);
                }
            }
            HubCommand::Removed { key, network } => {
                if let Some(bytes) = proto::key_from_text(&key) {
                    self.send_message(inner, &bytes, &ToDevice::Removed);
                    self.close_session(inner, &bytes);
                }
                let members: Vec<[u8; 32]> =
                    inner.sessions.iter().filter(|(_, s)| s.network == network).map(|(k, _)| *k).collect();
                for member in members {
                    self.send_message(inner, &member, &ToDevice::Gone { key: key.clone() });
                }
            }
        }
    }

    fn timers(&self, inner: &mut Inner) {
        let now = Instant::now();
        let stale: Vec<[u8; 32]> =
            inner.sessions.iter().filter(|(_, s)| now - s.last_valid > SESSION_IDLE).map(|(k, _)| *k).collect();
        for key in stale {
            self.close_session(inner, &key);
        }
        let Inner { sessions, scratch, .. } = inner;
        for session in sessions.values_mut() {
            if let TunnResult::WriteToNetwork(data) = session.tunn.update_timers(scratch) {
                if let Some(endpoint) = session.endpoint {
                    let _ = self.socket.send_to(data, endpoint);
                }
            }
        }
    }

    fn publish(&self, inner: &Inner, now: Instant) {
        let live = inner
            .sessions
            .values()
            .map(|s| {
                (
                    s.key_text.clone(),
                    Live {
                        endpoint: s.endpoint,
                        online: s.online(now),
                        last_hello: s.last_hello.map(|t| now - t),
                        version: s.version.clone(),
                        paths: s.paths.clone(),
                        relayed_bytes: s.relayed_bytes,
                    },
                )
            })
            .collect();
        *self.live.lock().unwrap() = live;
    }
}

fn peer_info(device: &crate::store::Device, inner: &Inner, now: Instant) -> PeerInfo {
    let session = proto::key_from_text(&device.public_key).and_then(|k| inner.sessions.get(&k));
    PeerInfo {
        key: device.public_key.clone(),
        name: device.name.clone(),
        kind: device.kind.clone(),
        address: device.address,
        candidates: session.map(Session::candidates).unwrap_or_default(),
        online: session.is_some_and(|s| s.online(now)),
        version: session.and_then(|s| s.version.clone()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn buckets_refill_over_time() {
        let mut bucket = Bucket::new(10.0);
        assert!(bucket.take(10.0));
        assert!(!bucket.take(1.0));
        bucket.last -= Duration::from_millis(500);
        assert!(bucket.take(4.0));
        assert!(!bucket.take(2.0));
    }
}
