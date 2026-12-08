//! Dashboard pages.

use link_core::proto::{format_code, kind_label};
use link_core::ui::{ago, bytes, escape, page};

/// Orbit Link ships inside Orbit Play: each release attaches its complete source.
pub const PROJECT_URL: &str = "https://github.com/saawant12/orbit-play-ps5/releases";
pub const RELEASES_URL: &str = "https://orbitplay.dev/";

pub struct DeviceView {
    pub id: String,
    pub name: String,
    pub kind: String,
    pub address: String,
    pub online: bool,
    pub last_hello: Option<u64>,
    /// Day of the last connection, as Unix time.
    pub last_seen: Option<u64>,
    pub endpoint: Option<String>,
    pub version: Option<String>,
    /// How this device reaches each other device: (name, path, rtt).
    pub paths: Vec<(String, String, Option<u32>)>,
    pub relayed_bytes: u64,
}

pub struct NetworkView {
    pub id: String,
    pub name: String,
    pub devices: Vec<DeviceView>,
}

pub struct HomeView {
    pub endpoint: Option<String>,
    pub suggested_host: String,
    pub udp_port: u16,
    pub networks: Vec<(String, String, usize, usize)>,
    pub relay: bool,
    pub open_networks: bool,
}

pub struct SettingsView {
    pub endpoint: Option<String>,
    pub endpoint_from_env: bool,
    pub suggested_host: String,
    pub udp_port: u16,
    pub server_key: String,
    pub password_from_env: bool,
    pub relay: bool,
    pub relay_limit: u64,
    pub open_networks: bool,
}

fn nav() -> &'static str {
    "<div class=\"row\" style=\"margin:-12px 0 20px\"><a class=\"btn secondary\" href=\"/\">Networks</a>\
     <a class=\"btn secondary\" href=\"/settings\">Settings</a>\
     <form class=\"inline\" method=\"post\" action=\"/logout\"><button class=\"btn secondary\">Sign out</button></form></div>"
}

fn notice_html(notice: Option<(bool, &str)>) -> String {
    notice.map_or(String::new(), |(ok, text)| {
        format!("<div class=\"notice {}\">{}</div>", if ok { "ok" } else { "bad" }, escape(text))
    })
}

/// What visitors who are not signed in see.
pub fn landing(name: &str, open_networks: bool) -> String {
    let how = if open_networks {
        "Anyone can start a network here: at home, open Orbit Play on your computer and turn on \
         <b>Console setup → Play away from home</b>, entering this server's address under \
         <b>Use your own Orbit Link server</b> unless it is Orbit Play's own."
    } else {
        "Devices join with a code from the owner of this server or from a device already in their network."
    };
    page(
        name,
        "Orbit Link server",
        None,
        &format!(
            "<div class=\"card\"><h2>Play your PS5 away from home</h2>\
             <p>This Orbit Link server helps your PS5 and your computers running Orbit Play find each other. \
             They then connect directly, encrypted end to end.</p>\
             <p class=\"muted\">{how}</p>\
             <p><a class=\"btn\" href=\"{RELEASES_URL}\">Get Orbit Play</a> <a class=\"btn secondary\" href=\"/login\">Operator sign in</a></p></div>"
        ),
    )
}

pub fn login(error: Option<&str>) -> String {
    page(
        "Orbit Link",
        "Server dashboard",
        None,
        &format!(
            "{}<div class=\"card\" style=\"max-width:420px\"><h2>Sign in</h2>\
             <form method=\"post\" action=\"/login\"><label for=\"password\">Admin password</label>\
             <input id=\"password\" type=\"password\" name=\"password\" autocomplete=\"current-password\" autofocus required>\
             <p><button class=\"btn\" type=\"submit\">Sign in</button></p></form>\
             <p class=\"muted small\">The password was printed in the server log on first start \
             (<code>docker compose logs orbit-link</code>), or set with <code>ORBIT_LINK_ADMIN_PASSWORD</code>.</p></div>",
            notice_html(error.map(|e| (false, e)))
        ),
    )
}

fn address_form(suggested_host: &str, udp_port: u16, current: Option<&str>) -> String {
    let value = current.map_or(format!("{suggested_host}:{udp_port}"), str::to_string);
    format!(
        "<form method=\"post\" action=\"/settings/address\">\
         <label for=\"endpoint\">Address devices use to reach this server</label>\
         <input id=\"endpoint\" name=\"endpoint\" value=\"{}\" placeholder=\"link.example.com:{udp_port}\" required>\
         <p class=\"muted small\">A domain name or public IP address, followed by the UDP port. The port must be reachable \
         over <b>UDP</b>: open it in your firewall, and forward it on your router if this server is at home.</p>\
         <p><button class=\"btn\" type=\"submit\">Save address</button></p></form>",
        escape(&value)
    )
}

pub fn home(view: &HomeView, notice: Option<(bool, &str)>) -> String {
    let mut body = String::from(nav());
    body.push_str(&notice_html(notice));
    if view.endpoint.is_none() {
        body.push_str(&format!(
            "<div class=\"card\"><h2>First, set the server address</h2>{}</div>",
            address_form(&view.suggested_host, view.udp_port, None)
        ));
    }
    let mut rows = String::new();
    for (id, name, devices, online) in &view.networks {
        rows.push_str(&format!(
            "<a class=\"card device\" href=\"/networks/{id}\"><span class=\"tag\">Network</span>\
             <b style=\"font-size:18px\">{}</b><span class=\"muted small\">{devices} device{} · {online} online</span></a>",
            escape(name),
            if *devices == 1 { "" } else { "s" },
        ));
    }
    let list = if rows.is_empty() {
        "<div class=\"card muted\">No networks yet. Create one, then enter its code on your PS5.</div>".to_string()
    } else {
        format!("<div class=\"grid\">{rows}</div>")
    };
    let mode = match (view.open_networks, view.relay) {
        (true, true) => "Anyone may create a network here. Traffic is relayed when devices cannot connect directly.",
        (true, false) => "Anyone may create a network here. This server does not relay traffic: devices connect directly only.",
        (false, true) => "Only devices with a code join. Traffic is relayed when devices cannot connect directly.",
        (false, false) => "Only devices with a code join. This server does not relay traffic.",
    };
    body.push_str(&format!(
        "<div class=\"row\" style=\"justify-content:space-between;margin-bottom:12px\"><h2 style=\"margin:0\">Networks</h2>\
         <form class=\"row\" method=\"post\" action=\"/networks\"><input name=\"name\" placeholder=\"Network name\" style=\"width:200px\">\
         <button class=\"btn\">New network</button></form></div>{list}<p class=\"muted small\">{mode}</p>"
    ));
    page("Orbit Link", "Server dashboard", Some((15, "/")), &body)
}

fn path_cell(device: &DeviceView) -> String {
    if device.paths.is_empty() {
        return "<span class=\"muted\">–</span>".into();
    }
    device
        .paths
        .iter()
        .map(|(name, path, rtt)| {
            let text = match (path.as_str(), rtt) {
                ("direct", Some(ms)) => format!("direct · {ms} ms"),
                ("direct", None) => "direct".to_string(),
                ("relay", _) => "relay".to_string(),
                _ => "not connected".to_string(),
            };
            format!("<div class=\"small\">{} → {text}</div>", escape(name))
        })
        .collect()
}

fn status_cell(device: &DeviceView) -> String {
    let (dot, text) = match (device.online, device.last_hello, device.last_seen) {
        (true, Some(age), _) => ("ok", format!("Online · {}", ago(age))),
        (false, _, Some(day)) => {
            let days = (crate::store::now().saturating_sub(day)) / 86400;
            ("bad", if days == 0 { "Offline · seen today".to_string() } else { format!("Offline · seen {days} days ago") })
        }
        _ => ("warn", "Never connected".to_string()),
    };
    format!("<span class=\"dot {dot}\"></span> {text}")
}

pub fn network(view: &NetworkView, code: Option<(&str, u64)>, notice: Option<(bool, &str)>) -> String {
    let mut body = String::from(nav());
    body.push_str(&notice_html(notice));
    if let Some((code, expires_in)) = code {
        body.push_str(&format!(
            "<div class=\"card\"><h2>Add a device to {}</h2><ol class=\"steps\">\
             <li>On the home network, open <a href=\"{RELEASES_URL}\">Orbit Play</a> on your computer and choose \
             <b>Console setup → Play away from home → Use your own Orbit Link server</b>.</li>\
             <li>Enter this server's address and the code below, then choose <b>Turn on</b>. The PS5 joins with \
             the code and adds your computer itself.</li></ol>\
             <p class=\"code\">{}</p><p class=\"muted small\">Works once, for {} minutes.</p></div>",
            escape(&view.name),
            escape(&format_code(code)),
            expires_in.div_ceil(60)
        ));
    }
    let mut rows = String::new();
    for device in &view.devices {
        let relayed = if device.relayed_bytes > 0 {
            format!("<div class=\"muted small\">{} relayed</div>", bytes(device.relayed_bytes))
        } else {
            String::new()
        };
        rows.push_str(&format!(
            "<tr><td><b>{name}</b><div class=\"muted small\">{kind} · {address}{version}</div></td>\
             <td>{status}<div class=\"muted small\">{endpoint}</div></td><td>{paths}{relayed}</td>\
             <td class=\"actions\"><details><summary>Edit</summary>\
             <form method=\"post\" action=\"/devices/{id}/rename\"><input name=\"name\" value=\"{name}\">\
             <p><button class=\"btn secondary\">Rename</button></p></form>\
             <form method=\"post\" action=\"/devices/{id}/remove\" onsubmit=\"return confirm('Remove this device? It must join again with a new code.')\">\
             <button class=\"btn danger\">Remove</button></form></details></td></tr>",
            id = device.id,
            name = escape(&device.name),
            kind = kind_label(&device.kind),
            address = device.address,
            version = device.version.as_ref().map_or(String::new(), |v| format!(" · v{}", escape(v))),
            status = status_cell(device),
            endpoint = device.endpoint.as_deref().map(escape).unwrap_or_default(),
            paths = path_cell(device),
        ));
    }
    let table = if rows.is_empty() {
        "<p class=\"muted\">No devices yet. Create a code and enter it on your PS5.</p>".to_string()
    } else {
        format!("<table class=\"devices\"><tr><th>Device</th><th>Status</th><th>Connections</th><th></th></tr>{rows}</table>")
    };
    body.push_str(&format!(
        "<div class=\"card\"><div class=\"row\" style=\"justify-content:space-between\"><h2 style=\"margin:0\">{name}</h2>\
         <form class=\"inline\" method=\"post\" action=\"/networks/{id}/code\"><button class=\"btn\">Add a device</button></form></div>\
         <div style=\"margin-top:12px\">{table}</div></div>\
         <div class=\"card\"><h2>Network settings</h2><form method=\"post\" action=\"/networks/{id}/rename\" class=\"row\">\
         <input name=\"name\" value=\"{name}\" style=\"max-width:280px\"><button class=\"btn secondary\">Rename</button></form>\
         <form method=\"post\" action=\"/networks/{id}/delete\" style=\"margin-top:14px\" \
         onsubmit=\"return confirm('Delete this network and remove all its devices?')\"><button class=\"btn danger\">Delete network</button></form></div>",
        id = view.id,
        name = escape(&view.name),
    ));
    let url = format!("/networks/{}", view.id);
    page("Orbit Link", "Server dashboard", code.is_none().then_some((10, url.as_str())), &body)
}

pub fn settings(view: &SettingsView, notice: Option<(bool, &str)>) -> String {
    let mut body = String::from(nav());
    body.push_str(&notice_html(notice));
    let address = if view.endpoint_from_env {
        format!(
            "<p>Devices connect to <b>{}</b>.</p><p class=\"muted small\">Set by <code>ORBIT_LINK_PUBLIC_HOST</code>.</p>",
            escape(view.endpoint.as_deref().unwrap_or(""))
        )
    } else {
        address_form(&view.suggested_host, view.udp_port, view.endpoint.as_deref())
    };
    let password = if view.password_from_env {
        "<p class=\"muted\">The password is set by <code>ORBIT_LINK_ADMIN_PASSWORD</code>.</p>".to_string()
    } else {
        "<form method=\"post\" action=\"/settings/password\">\
         <label for=\"current\">Current password</label><input id=\"current\" type=\"password\" name=\"current\" autocomplete=\"current-password\" required>\
         <label for=\"new\">New password (at least 10 characters)</label><input id=\"new\" type=\"password\" name=\"new\" autocomplete=\"new-password\" minlength=\"10\" required>\
         <p><button class=\"btn\" type=\"submit\">Change password</button></p></form>"
            .to_string()
    };
    let relay = match (view.relay, view.relay_limit) {
        (false, _) => "Off. Devices connect directly only (<code>ORBIT_LINK_RELAY=off</code>).".to_string(),
        (true, 0) => "On, without a speed limit.".to_string(),
        (true, limit) => format!("On, up to {} Mbit/s per device.", limit * 8 / 1_000_000),
    };
    body.push_str(&format!(
        "<div class=\"two\"><div class=\"card\"><h2>Server address</h2>{address}</div>\
         <div class=\"card\"><h2>Admin password</h2>{password}</div></div>\
         <div class=\"card\"><h2>About this server</h2><table>\
         <tr><th>Relay</th><td>{relay}</td></tr>\
         <tr><th>New networks</th><td>{open}</td></tr>\
         <tr><th>Server key</th><td><code class=\"small\">{key}</code></td></tr>\
         <tr><th>Version</th><td>{version} · <a href=\"{PROJECT_URL}\">source code</a></td></tr></table></div>",
        open = if view.open_networks {
            "Anyone may create one (<code>ORBIT_LINK_OPEN_NETWORKS=on</code>)"
        } else {
            "Only from this dashboard"
        },
        key = escape(&view.server_key),
        version = link_core::VERSION,
    ));
    page("Orbit Link", "Server dashboard", None, &body)
}
