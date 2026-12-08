//! HTTP routes: the join API devices use, and the operator's dashboard.

use std::net::{IpAddr, SocketAddr};
use std::sync::{Arc, Mutex};

use axum::extract::{ConnectInfo, Form, Path, Query, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{Html, IntoResponse, Redirect, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use link_core::proto::{self, ApiError, JoinRequest, JoinResponse, ServerInfo, KIND_COMPUTER, KIND_PS5};
use serde::Deserialize;
use serde_json::json;

use crate::auth::{self, Limiter, Sessions, SESSION_COOKIE};
use crate::hub::{Hub, HubCommand, Live};
use crate::pages::{self, DeviceView, HomeView, NetworkView, SettingsView};
use crate::store::{Network, Store};

pub struct AppState {
    pub store: Arc<Mutex<Store>>,
    pub hub: Arc<Hub>,
    pub sessions: Sessions,
    pub login_limit: Limiter,
    pub join_limit: Limiter,
    pub create_limit: Limiter,
    pub env_password_hash: Option<String>,
    pub endpoint_from_env: bool,
    pub udp_port: u16,
    pub trust_proxy: bool,
    /// With `trust_proxy`: a header the proxy sets to the visitor's address,
    /// such as Cloudflare's `cf-connecting-ip`, read before X-Forwarded-For.
    pub client_ip_header: Option<String>,
    pub open_networks: bool,
    pub max_networks: usize,
    pub relay_limit: u64,
    pub name: String,
}

type Shared = Arc<AppState>;

pub fn router(state: Shared) -> Router {
    Router::new()
        .route("/healthz", get(|| async { "ok" }))
        .route("/login", get(login_page).post(login))
        .route("/logout", post(logout))
        .route("/", get(home))
        .route("/networks", post(create_network))
        .route("/networks/{id}", get(network_page))
        .route("/networks/{id}/code", post(network_code))
        .route("/networks/{id}/rename", post(rename_network))
        .route("/networks/{id}/delete", post(delete_network))
        .route("/devices/{id}/rename", post(rename_device))
        .route("/devices/{id}/remove", post(remove_device))
        .route("/settings", get(settings_page))
        .route("/settings/address", post(set_address))
        .route("/settings/password", post(set_password))
        .route(proto::API_INFO, get(info))
        .route(proto::API_JOIN, post(join))
        .route("/api/v2/status", get(api_status))
        .route("/api/v2/networks", post(api_create_network))
        .route("/api/v2/networks/{id}/code", post(api_network_code))
        .with_state(state)
}

impl AppState {
    fn authed(&self, headers: &HeaderMap) -> bool {
        session_token(headers).is_some_and(|token| self.sessions.valid(&token))
    }

    fn check_password(&self, password: &str) -> bool {
        if let Some(hash) = &self.env_password_hash {
            return auth::verify_password(hash, password);
        }
        let hash = self.store.lock().unwrap().state.admin_hash.clone();
        hash.is_some_and(|h| auth::verify_password(&h, password))
    }

    fn client_ip(&self, headers: &HeaderMap, peer: SocketAddr) -> IpAddr {
        if self.trust_proxy {
            if let Some(ip) = self
                .client_ip_header
                .as_deref()
                .and_then(|name| headers.get(name))
                .and_then(|v| v.to_str().ok())
                .and_then(|v| v.trim().parse().ok())
            {
                return ip;
            }
            if let Some(ip) = headers
                .get("x-forwarded-for")
                .and_then(|v| v.to_str().ok())
                .and_then(|v| v.split(',').next())
                .and_then(|v| v.trim().parse().ok())
            {
                return ip;
            }
        }
        peer.ip()
    }

    fn network_view(&self, network: &Network) -> NetworkView {
        let live = self.hub.live();
        let name_of = |key: &str| network.devices.iter().find(|d| d.public_key == key).map(|d| d.name.clone());
        NetworkView {
            id: network.id.clone(),
            name: network.name.clone(),
            devices: network
                .devices
                .iter()
                .map(|device| {
                    let live = live.get(&device.public_key).cloned().unwrap_or_default();
                    DeviceView {
                        id: device.id.clone(),
                        name: device.name.clone(),
                        kind: device.kind.clone(),
                        address: device.address.to_string(),
                        online: live.online,
                        last_hello: live.last_hello.map(|d| d.as_secs()),
                        last_seen: device.last_seen,
                        endpoint: live.endpoint.map(|e| e.to_string()),
                        version: live.version.clone(),
                        paths: live
                            .paths
                            .iter()
                            .filter_map(|p| Some((name_of(&p.key)?, p.path.clone(), p.rtt_ms)))
                            .collect(),
                        relayed_bytes: live.relayed_bytes,
                    }
                })
                .collect(),
        }
    }
}

fn session_token(headers: &HeaderMap) -> Option<String> {
    let cookies = headers.get(header::COOKIE)?.to_str().ok()?;
    cookies.split(';').find_map(|c| c.trim().strip_prefix(&format!("{SESSION_COOKIE}=")).map(str::to_string))
}

/// Host the browser used, without the port; used to suggest the server address.
fn request_host(headers: &HeaderMap) -> String {
    let host = headers
        .get("x-forwarded-host")
        .or_else(|| headers.get(header::HOST))
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    let host = host.split(',').next().unwrap_or("").trim();
    if host.starts_with('[') {
        host.split(']').next().map(|h| format!("{h}]")).unwrap_or_default()
    } else {
        host.split(':').next().unwrap_or("").to_string()
    }
}

/// Rejects form posts made by other web sites.
fn same_origin(headers: &HeaderMap) -> bool {
    let Some(origin) = headers.get(header::ORIGIN).and_then(|v| v.to_str().ok()) else { return true };
    let origin_host = origin.split_once("://").map_or("", |(_, rest)| rest);
    [headers.get("x-forwarded-host"), headers.get(header::HOST)]
        .into_iter()
        .flatten()
        .filter_map(|v| v.to_str().ok())
        .any(|host| host.split(',').next().unwrap_or("").trim() == origin_host)
}

/// Signed in, and not a cross-site post.
fn guard(state: &AppState, headers: &HeaderMap) -> Option<Response> {
    if !state.authed(headers) {
        return Some(Redirect::to("/login").into_response());
    }
    if !same_origin(headers) {
        return Some((StatusCode::FORBIDDEN, "Cross-site request refused.").into_response());
    }
    None
}

fn server_error(message: String) -> Response {
    (StatusCode::INTERNAL_SERVER_ERROR, message).into_response()
}

fn api_error(status: StatusCode, message: impl Into<String>) -> Response {
    (status, Json(ApiError { error: message.into() })).into_response()
}

/// Accepts `host`, `host:port`, `[v6]:port` or a bare IPv6 address.
pub fn normalize_endpoint(text: &str, default_port: u16) -> Result<String, String> {
    let text = text.trim().trim_start_matches("https://").trim_start_matches("http://").trim_end_matches('/');
    if text.is_empty() || text.contains(char::is_whitespace) || text.contains('/') {
        return Err("Enter a host name or IP address, such as link.example.com:41700.".into());
    }
    if text.starts_with('[') {
        return Ok(if text.contains("]:") { text.to_string() } else { format!("{text}:{default_port}") });
    }
    match text.matches(':').count() {
        0 => Ok(format!("{text}:{default_port}")),
        1 => {
            let (host, port) = text.split_once(':').unwrap();
            port.parse::<u16>().map_err(|_| "The port must be a number.".to_string())?;
            Ok(format!("{host}:{port}"))
        }
        _ => Ok(format!("[{text}]:{default_port}")),
    }
}

async fn login_page(State(state): State<Shared>, headers: HeaderMap) -> Response {
    if state.authed(&headers) {
        return Redirect::to("/").into_response();
    }
    Html(pages::login(None)).into_response()
}

#[derive(Deserialize)]
struct LoginForm {
    password: String,
}

async fn login(
    State(state): State<Shared>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
    Form(form): Form<LoginForm>,
) -> Response {
    if !same_origin(&headers) {
        return (StatusCode::FORBIDDEN, "Cross-site request refused.").into_response();
    }
    if !state.login_limit.allow(state.client_ip(&headers, peer)) {
        return (StatusCode::TOO_MANY_REQUESTS, Html(pages::login(Some("Too many attempts. Wait a few minutes."))))
            .into_response();
    }
    let checker = state.clone();
    let ok = tokio::task::spawn_blocking(move || checker.check_password(&form.password)).await.unwrap_or(false);
    if !ok {
        return (StatusCode::UNAUTHORIZED, Html(pages::login(Some("That password is not right.")))).into_response();
    }
    let token = state.sessions.create();
    let secure = headers.get("x-forwarded-proto").is_some_and(|v| v == "https");
    let cookie = format!(
        "{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200{}",
        if secure { "; Secure" } else { "" }
    );
    let mut response = Redirect::to("/").into_response();
    response.headers_mut().insert(header::SET_COOKIE, HeaderValue::from_str(&cookie).unwrap());
    response
}

async fn logout(State(state): State<Shared>, headers: HeaderMap) -> Response {
    if let Some(token) = session_token(&headers) {
        state.sessions.remove(&token);
    }
    let mut response = Redirect::to("/login").into_response();
    let expired = format!("{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0");
    response.headers_mut().insert(header::SET_COOKIE, HeaderValue::from_str(&expired).unwrap());
    response
}

#[derive(Deserialize)]
struct NoticeQuery {
    notice: Option<String>,
}

fn notice_text(query: &NoticeQuery) -> Option<(bool, &'static str)> {
    match query.notice.as_deref() {
        Some("removed") => Some((true, "Device removed.")),
        Some("renamed") => Some((true, "Saved.")),
        Some("deleted") => Some((true, "Network deleted.")),
        Some("address") => Some((true, "Server address saved.")),
        _ => None,
    }
}

async fn home(State(state): State<Shared>, headers: HeaderMap, Query(query): Query<NoticeQuery>) -> Response {
    if !state.authed(&headers) {
        return Html(pages::landing(&state.name, state.open_networks)).into_response();
    }
    let live = state.hub.live();
    let store = state.store.lock().unwrap();
    let mut networks: Vec<(String, String, usize, usize)> = store
        .state
        .networks
        .iter()
        .map(|n| {
            let online = n.devices.iter().filter(|d| live.get(&d.public_key).is_some_and(|l| l.online)).count();
            (n.id.clone(), n.name.clone(), n.devices.len(), online)
        })
        .collect();
    networks.reverse(); // newest first
    networks.truncate(500);
    let view = HomeView {
        endpoint: store.state.public_host.clone(),
        suggested_host: request_host(&headers),
        udp_port: state.udp_port,
        networks,
        relay: state.hub.relay(),
        open_networks: state.open_networks,
    };
    Html(pages::home(&view, notice_text(&query))).into_response()
}

#[derive(Deserialize)]
struct NameForm {
    name: Option<String>,
}

async fn create_network(State(state): State<Shared>, headers: HeaderMap, Form(form): Form<NameForm>) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    let mut store = state.store.lock().unwrap();
    let id = match store.create_network(form.name.as_deref().unwrap_or("")) {
        Ok(id) => id,
        Err(e) => return server_error(e),
    };
    let code = store.new_code(&id);
    let network = store.network(&id).cloned().unwrap();
    drop(store);
    let view = state.network_view(&network);
    match code {
        Ok((code, expires_in)) => Html(pages::network(&view, Some((&code, expires_in)), None)).into_response(),
        Err(e) => server_error(e),
    }
}

async fn network_page(
    State(state): State<Shared>,
    headers: HeaderMap,
    Path(id): Path<String>,
    Query(query): Query<NoticeQuery>,
) -> Response {
    if !state.authed(&headers) {
        return Redirect::to("/login").into_response();
    }
    let Some(network) = state.store.lock().unwrap().network(&id).cloned() else {
        return (StatusCode::NOT_FOUND, "No such network").into_response();
    };
    Html(pages::network(&state.network_view(&network), None, notice_text(&query))).into_response()
}

async fn network_code(State(state): State<Shared>, headers: HeaderMap, Path(id): Path<String>) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    let (code, network) = {
        let mut store = state.store.lock().unwrap();
        (store.new_code(&id), store.network(&id).cloned())
    };
    let Some(network) = network else {
        return (StatusCode::NOT_FOUND, "No such network").into_response();
    };
    let view = state.network_view(&network);
    match code {
        Ok((code, expires_in)) => Html(pages::network(&view, Some((&code, expires_in)), None)).into_response(),
        Err(e) => Html(pages::network(&view, None, Some((false, &e)))).into_response(),
    }
}

async fn rename_network(State(state): State<Shared>, headers: HeaderMap, Path(id): Path<String>, Form(form): Form<NameForm>) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    if let Err(e) = state.store.lock().unwrap().rename_network(&id, form.name.as_deref().unwrap_or("")) {
        return (StatusCode::NOT_FOUND, e).into_response();
    }
    state.hub.command(HubCommand::NetworkChanged(id.clone()));
    Redirect::to(&format!("/networks/{id}?notice=renamed")).into_response()
}

async fn delete_network(State(state): State<Shared>, headers: HeaderMap, Path(id): Path<String>) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    let keys = match state.store.lock().unwrap().delete_network(&id) {
        Ok(keys) => keys,
        Err(e) => return (StatusCode::NOT_FOUND, e).into_response(),
    };
    for key in keys {
        state.hub.command(HubCommand::Removed { key, network: id.clone() });
    }
    Redirect::to("/?notice=deleted").into_response()
}

async fn rename_device(State(state): State<Shared>, headers: HeaderMap, Path(id): Path<String>, Form(form): Form<NameForm>) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    let result = {
        let mut store = state.store.lock().unwrap();
        match store.device_by_id(&id).map(|(_, d)| d.public_key.clone()) {
            Some(key) => store.rename_device(&key, form.name.as_deref().unwrap_or("")),
            None => Err("no such device".into()),
        }
    };
    match result {
        Ok(network) => {
            state.hub.command(HubCommand::NetworkChanged(network.clone()));
            Redirect::to(&format!("/networks/{network}?notice=renamed")).into_response()
        }
        Err(e) => (StatusCode::NOT_FOUND, e).into_response(),
    }
}

async fn remove_device(State(state): State<Shared>, headers: HeaderMap, Path(id): Path<String>) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    let result = {
        let mut store = state.store.lock().unwrap();
        match store.device_by_id(&id).map(|(_, d)| d.public_key.clone()) {
            Some(key) => store.remove_device(&key),
            None => Err("no such device".into()),
        }
    };
    match result {
        Ok((network, key)) => {
            state.hub.command(HubCommand::Removed { key, network: network.clone() });
            Redirect::to(&format!("/networks/{network}?notice=removed")).into_response()
        }
        Err(e) => (StatusCode::NOT_FOUND, e).into_response(),
    }
}

fn settings_view(state: &AppState, headers: &HeaderMap) -> SettingsView {
    let store = state.store.lock().unwrap();
    SettingsView {
        endpoint: store.state.public_host.clone(),
        endpoint_from_env: state.endpoint_from_env,
        suggested_host: request_host(headers),
        udp_port: state.udp_port,
        server_key: store.server_public_key(),
        password_from_env: state.env_password_hash.is_some(),
        relay: state.hub.relay(),
        relay_limit: state.relay_limit,
        open_networks: state.open_networks,
    }
}

async fn settings_page(State(state): State<Shared>, headers: HeaderMap) -> Response {
    if !state.authed(&headers) {
        return Redirect::to("/login").into_response();
    }
    Html(pages::settings(&settings_view(&state, &headers), None)).into_response()
}

#[derive(Deserialize)]
struct AddressForm {
    endpoint: String,
}

async fn set_address(State(state): State<Shared>, headers: HeaderMap, Form(form): Form<AddressForm>) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    if state.endpoint_from_env {
        return (StatusCode::CONFLICT, "The address is set by ORBIT_LINK_PUBLIC_HOST.").into_response();
    }
    let endpoint = match normalize_endpoint(&form.endpoint, state.udp_port) {
        Ok(endpoint) => endpoint,
        Err(e) => return Html(pages::settings(&settings_view(&state, &headers), Some((false, &e)))).into_response(),
    };
    {
        let mut store = state.store.lock().unwrap();
        store.state.public_host = Some(endpoint);
        if let Err(e) = store.save() {
            return server_error(e);
        }
    }
    Redirect::to("/?notice=address").into_response()
}

#[derive(Deserialize)]
struct PasswordForm {
    current: String,
    new: String,
}

async fn set_password(
    State(state): State<Shared>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
    Form(form): Form<PasswordForm>,
) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    let view = || settings_view(&state, &headers);
    if state.env_password_hash.is_some() {
        return Html(pages::settings(&view(), Some((false, "The password is set by ORBIT_LINK_ADMIN_PASSWORD.")))).into_response();
    }
    if !state.login_limit.allow(state.client_ip(&headers, peer)) {
        return Html(pages::settings(&view(), Some((false, "Too many attempts. Wait a few minutes.")))).into_response();
    }
    if form.new.chars().count() < 10 {
        return Html(pages::settings(&view(), Some((false, "Use at least 10 characters.")))).into_response();
    }
    let checker = state.clone();
    let current = form.current.clone();
    let ok = tokio::task::spawn_blocking(move || checker.check_password(&current)).await.unwrap_or(false);
    if !ok {
        return Html(pages::settings(&view(), Some((false, "The current password is not right.")))).into_response();
    }
    let hash = match auth::hash_password(&form.new) {
        Ok(hash) => hash,
        Err(e) => return server_error(e),
    };
    {
        let mut store = state.store.lock().unwrap();
        store.state.admin_hash = Some(hash);
        if let Err(e) = store.save() {
            return server_error(e);
        }
    }
    // Sign out every other browser; this one signs in again.
    state.sessions.clear();
    Redirect::to("/login").into_response()
}

async fn info(State(state): State<Shared>) -> Response {
    Json(ServerInfo {
        name: state.name.clone(),
        version: link_core::VERSION.to_string(),
        open_networks: state.open_networks,
        relay: state.hub.relay(),
    })
    .into_response()
}

async fn join(
    State(state): State<Shared>,
    ConnectInfo(peer): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
    Json(request): Json<JoinRequest>,
) -> Response {
    let client = state.client_ip(&headers, peer);
    if !state.join_limit.allow(client) {
        return api_error(StatusCode::TOO_MANY_REQUESTS, "Too many attempts. Wait a minute and try again.");
    }
    if request.kind != KIND_PS5 && request.kind != KIND_COMPUTER {
        return api_error(StatusCode::BAD_REQUEST, "Unknown kind of device.");
    }
    let mut store = state.store.lock().unwrap();
    let Some(endpoint) = store.state.public_host.clone() else {
        return api_error(StatusCode::SERVICE_UNAVAILABLE, "This server is not set up yet: its address is missing.");
    };
    let network = match (&request.code, &request.create) {
        (Some(code), _) if !code.is_empty() => match store.redeem(code) {
            Some(network) => network,
            None => return api_error(StatusCode::NOT_FOUND, "That code is not valid or has expired. Create a new one."),
        },
        (_, Some(name)) => {
            if !state.open_networks {
                return api_error(
                    StatusCode::FORBIDDEN,
                    "This server does not let devices create networks. Use a code from its dashboard or from one of your devices.",
                );
            }
            if store.state.networks.len() >= state.max_networks {
                return api_error(StatusCode::SERVICE_UNAVAILABLE, "This server is full. Try again later or use your own server.");
            }
            if !state.create_limit.allow(client) {
                return api_error(StatusCode::TOO_MANY_REQUESTS, "Too many new networks from your address. Try again later.");
            }
            match store.create_network(name) {
                Ok(id) => id,
                Err(e) => return api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
            }
        }
        _ => return api_error(StatusCode::BAD_REQUEST, "Enter a code, or create a new network."),
    };
    let device = match store.add_device(&network, &request.name, &request.kind, &request.public_key) {
        Ok(device) => device,
        Err(e) => return api_error(StatusCode::CONFLICT, e),
    };
    let network_name = store.network(&network).map(|n| n.name.clone()).unwrap_or_default();
    let response = JoinResponse {
        device_id: device.id,
        network_id: network.clone(),
        network: network_name,
        name: device.name,
        address: device.address,
        server_key: store.server_public_key(),
        endpoint,
        relay: state.hub.relay(),
    };
    drop(store);
    state.hub.command(HubCommand::NetworkChanged(network));
    let mut response = Json(response).into_response();
    response.headers_mut().insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response
}

fn live_json(live: &Live) -> serde_json::Value {
    json!({
        "online": live.online,
        "endpoint": live.endpoint.map(|e| e.to_string()),
        "last_hello_seconds": live.last_hello.map(|d| d.as_secs()),
        "version": live.version,
        "paths": live.paths,
        "relayed_bytes": live.relayed_bytes,
    })
}

async fn api_status(State(state): State<Shared>, headers: HeaderMap) -> Response {
    if !state.authed(&headers) {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    let live = state.hub.live();
    let store = state.store.lock().unwrap();
    let networks: Vec<_> = store
        .state
        .networks
        .iter()
        .map(|n| {
            let devices: Vec<_> = n
                .devices
                .iter()
                .map(|d| {
                    let mut value = json!({
                        "id": d.id, "name": d.name, "kind": d.kind, "address": d.address.to_string(),
                        "key": d.public_key, "last_seen": d.last_seen,
                    });
                    value["live"] = live.get(&d.public_key).map(live_json).unwrap_or(json!(null));
                    value["online"] = json!(live.get(&d.public_key).is_some_and(|l| l.online));
                    value
                })
                .collect();
            json!({ "id": n.id, "name": n.name, "devices": devices })
        })
        .collect();
    Json(json!({
        "version": link_core::VERSION,
        "endpoint": store.state.public_host,
        "relay": state.hub.relay(),
        "open_networks": state.open_networks,
        "networks": networks,
    }))
    .into_response()
}

async fn api_create_network(State(state): State<Shared>, headers: HeaderMap, Json(body): Json<serde_json::Value>) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    let name = body.get("name").and_then(|v| v.as_str()).unwrap_or("");
    let mut store = state.store.lock().unwrap();
    let id = match store.create_network(name) {
        Ok(id) => id,
        Err(e) => return api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    };
    match store.new_code(&id) {
        Ok((code, expires_in)) => Json(json!({ "id": id, "code": proto::format_code(&code), "expires_in": expires_in })).into_response(),
        Err(e) => api_error(StatusCode::INTERNAL_SERVER_ERROR, e),
    }
}

async fn api_network_code(State(state): State<Shared>, headers: HeaderMap, Path(id): Path<String>) -> Response {
    if let Some(response) = guard(&state, &headers) {
        return response;
    }
    match state.store.lock().unwrap().new_code(&id) {
        Ok((code, expires_in)) => Json(json!({ "code": proto::format_code(&code), "expires_in": expires_in })).into_response(),
        Err(e) => api_error(StatusCode::NOT_FOUND, e),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_server_addresses() {
        assert_eq!(normalize_endpoint("link.example.com", 41700).unwrap(), "link.example.com:41700");
        assert_eq!(normalize_endpoint("https://link.example.com/", 41700).unwrap(), "link.example.com:41700");
        assert_eq!(normalize_endpoint("203.0.113.5:4000", 41700).unwrap(), "203.0.113.5:4000");
        assert_eq!(normalize_endpoint("2001:db8::1", 41700).unwrap(), "[2001:db8::1]:41700");
        assert_eq!(normalize_endpoint("[2001:db8::1]:9", 41700).unwrap(), "[2001:db8::1]:9");
        assert!(normalize_endpoint("a b", 41700).is_err());
        assert!(normalize_endpoint("host:port", 41700).is_err());
    }
}
