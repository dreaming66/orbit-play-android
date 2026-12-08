//! Orbit Link server: helps devices find each other, passes their
//! hole-punching messages and, optionally, relays their encrypted traffic.
//! Configured with environment variables; see README.md.

mod auth;
mod hub;
mod pages;
mod store;
mod web;

use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use auth::{Limiter, Sessions};
use hub::{Hub, HubCommand, HubConfig};
use store::Store;
use web::AppState;

fn env(name: &str) -> Option<String> {
    std::env::var(name).ok().map(|v| v.trim().to_string()).filter(|v| !v.is_empty())
}

fn env_parse<T: std::str::FromStr>(name: &str, default: T) -> T {
    match env(name) {
        Some(value) => value.parse().unwrap_or_else(|_| fail(&format!("{name} has an invalid value: {value}"))),
        None => default,
    }
}

fn env_switch(name: &str, default: bool) -> bool {
    match env(name).map(|v| v.to_ascii_lowercase()).as_deref() {
        None => default,
        Some("1" | "on" | "true" | "yes") => true,
        Some("0" | "off" | "false" | "no") => false,
        Some(other) => fail(&format!("{name} must be on or off, not {other}")),
    }
}

fn fail(message: &str) -> ! {
    eprintln!("orbit-link-server: {message}");
    std::process::exit(1);
}

/// `orbit-link-server healthcheck`: used by the container health check.
fn healthcheck(http: SocketAddr) -> ! {
    let port = http.port();
    let ok = TcpStream::connect_timeout(&SocketAddr::from((Ipv4Addr::LOCALHOST, port)), Duration::from_secs(3))
        .and_then(|mut stream| {
            stream.set_read_timeout(Some(Duration::from_secs(3)))?;
            stream.write_all(b"GET /healthz HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")?;
            let mut response = String::new();
            stream.read_to_string(&mut response)?;
            Ok(response.starts_with("HTTP/1.1 200"))
        })
        .unwrap_or(false);
    std::process::exit(if ok { 0 } else { 1 });
}

#[tokio::main]
async fn main() {
    let http: SocketAddr = env_parse("ORBIT_LINK_HTTP", SocketAddr::from(([0, 0, 0, 0], 8080)));
    match std::env::args().nth(1).as_deref() {
        Some("healthcheck") => healthcheck(http),
        Some("--version") => {
            println!("orbit-link-server {}", link_core::VERSION);
            return;
        }
        Some(other) => fail(&format!("unknown argument {other}")),
        None => {}
    }

    let data = PathBuf::from(env("ORBIT_LINK_DATA").unwrap_or_else(|| "/data".into()));
    let udp_port: u16 = env_parse("ORBIT_LINK_UDP_PORT", link_core::proto::SERVER_PORT);
    let public_port: u16 = env_parse("ORBIT_LINK_PUBLIC_UDP_PORT", udp_port);
    let relay = env_switch("ORBIT_LINK_RELAY", true);
    let relay_mbps: u64 = env_parse("ORBIT_LINK_RELAY_MBPS", 0);
    let open_networks = env_switch("ORBIT_LINK_OPEN_NETWORKS", false);
    let max_devices: usize = env_parse("ORBIT_LINK_MAX_DEVICES", 50);
    let max_networks: usize = env_parse("ORBIT_LINK_MAX_NETWORKS", 10_000);
    let prune_days: u64 = env_parse("ORBIT_LINK_PRUNE_DAYS", 0);
    let prune_unused_hours: u64 = env_parse("ORBIT_LINK_PRUNE_UNUSED_HOURS", 0);
    let name = env("ORBIT_LINK_NAME").unwrap_or_else(|| "Orbit Link".into());

    let mut store = Store::open(&data, max_devices).unwrap_or_else(|e| fail(&e));
    let endpoint_from_env = match env("ORBIT_LINK_PUBLIC_HOST") {
        Some(host) => {
            let endpoint = web::normalize_endpoint(&host, public_port).unwrap_or_else(|e| fail(&e));
            if store.state.public_host.as_deref() != Some(endpoint.as_str()) {
                store.state.public_host = Some(endpoint);
                store.save().unwrap_or_else(|e| fail(&e));
            }
            true
        }
        None => false,
    };

    let env_password_hash = env("ORBIT_LINK_ADMIN_PASSWORD").map(|p| {
        if p.chars().count() < 10 {
            fail("ORBIT_LINK_ADMIN_PASSWORD must have at least 10 characters");
        }
        auth::hash_password(&p).unwrap_or_else(|e| fail(&e))
    });
    let mut new_password = None;
    if env_password_hash.is_none() && store.state.admin_hash.is_none() {
        let password = auth::generate_password();
        store.state.admin_hash = Some(auth::hash_password(&password).unwrap_or_else(|e| fail(&e)));
        store.save().unwrap_or_else(|e| fail(&e));
        new_password = Some(password);
    }

    let secret = link_core::keys::parse_secret(&store.state.server_private_key).unwrap_or_else(|e| fail(&e));
    let endpoint = store.state.public_host.clone();
    let store = Arc::new(Mutex::new(store));
    let relay_bytes_per_second = relay_mbps * 1_000_000 / 8;
    let hub = Hub::bind(
        SocketAddr::from(([0, 0, 0, 0], udp_port)),
        secret,
        store.clone(),
        HubConfig { relay, relay_bytes_per_second },
    )
    .unwrap_or_else(|e| fail(&format!("cannot listen on UDP {udp_port}: {e}")));
    let hub_thread = hub.clone();
    std::thread::Builder::new()
        .name("hub".into())
        .spawn(move || hub_thread.run())
        .unwrap_or_else(|e| fail(&e.to_string()));

    println!("Orbit Link server {}", link_core::VERSION);
    println!("  Dashboard:     http://{http}");
    println!("  Devices:       UDP {udp_port}");
    println!("  Relay:         {}", match (relay, relay_mbps) {
        (false, _) => "off (devices connect directly only)".to_string(),
        (true, 0) => "on".to_string(),
        (true, limit) => format!("on, up to {limit} Mbit/s per device"),
    });
    println!("  New networks:  {}", if open_networks { "anyone may create one" } else { "from the dashboard only" });
    match endpoint {
        Some(endpoint) => println!("  Devices connect to {endpoint}"),
        None => println!("  Open the dashboard to set the address devices connect to."),
    }
    if let Some(password) = &new_password {
        println!();
        println!("  Admin password: {password}");
        println!("  (shown once; change it in Settings, or set ORBIT_LINK_ADMIN_PASSWORD)");
    }
    println!();

    let state = Arc::new(AppState {
        store: store.clone(),
        hub: hub.clone(),
        sessions: Sessions::default(),
        login_limit: Limiter::new(Duration::from_secs(300), 10, 100),
        join_limit: Limiter::new(Duration::from_secs(60), 10, 120),
        create_limit: Limiter::new(Duration::from_secs(3600), 5, 200),
        env_password_hash,
        endpoint_from_env,
        udp_port: public_port,
        trust_proxy: env_switch("ORBIT_LINK_TRUST_PROXY", false),
        client_ip_header: env("ORBIT_LINK_CLIENT_IP_HEADER").map(|h| h.to_ascii_lowercase()),
        open_networks,
        max_networks,
        relay_limit: relay_bytes_per_second,
        name,
    });
    if prune_days > 0 || prune_unused_hours > 0 {
        let (store, hub) = (store.clone(), hub.clone());
        tokio::spawn(async move {
            // Hourly: networks nobody connected to are cleared within an hour of their limit.
            let mut tick = tokio::time::interval(Duration::from_secs(3600));
            loop {
                tick.tick().await;
                let mut removed = Vec::new();
                if prune_days > 0 {
                    let stale = store.lock().unwrap().prune(prune_days);
                    if !stale.is_empty() {
                        println!("Deleted {} networks unused for {prune_days} days", stale.len());
                    }
                    removed.extend(stale);
                }
                if prune_unused_hours > 0 {
                    let unused = store.lock().unwrap().prune_unused(prune_unused_hours);
                    if !unused.is_empty() {
                        println!("Deleted {} networks no device connected to within {prune_unused_hours} hours", unused.len());
                    }
                    removed.extend(unused);
                }
                for network in removed {
                    hub.command(HubCommand::NetworkChanged(network));
                }
            }
        });
    }
    let listener = tokio::net::TcpListener::bind(http)
        .await
        .unwrap_or_else(|e| fail(&format!("cannot listen on {http}: {e}")));
    let app = web::router(state).into_make_service_with_connect_info::<SocketAddr>();
    axum::serve(listener, app)
        .with_graceful_shutdown(async {
            let ctrl_c = tokio::signal::ctrl_c();
            let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
                .unwrap_or_else(|e| fail(&e.to_string()));
            tokio::select! {
                _ = ctrl_c => {},
                _ = term.recv() => {},
            }
        })
        .await
        .unwrap_or_else(|e| fail(&e.to_string()));
}
