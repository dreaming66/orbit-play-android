//! Orbit Link inside the Orbit Play helper on the PS5. The helper (C, in
//! `ps5/payload`) starts the engine on its own thread and runs actions for
//! the computer it trusts; see `ps5/payload/link.h` for the C side.

use std::ffi::{c_char, c_int, c_ushort, CStr, CString};
use std::path::PathBuf;
use std::sync::{Arc, Mutex, OnceLock};

use link_core::app::{Embedded, Platform};

extern "C" {
    /// Shows a console notification. Supplied by the helper.
    fn orbit_link_notify(message: *const c_char);
}

struct Ps5 {
    dir: PathBuf,
}

impl Platform for Ps5 {
    fn notify(&self, message: &str) {
        link_core::log!("notification: {message}");
        if let Ok(text) = CString::new(message) {
            unsafe { orbit_link_notify(text.as_ptr()) };
        }
    }
    fn data_dir(&self) -> PathBuf {
        self.dir.clone()
    }
    fn kind(&self) -> &'static str {
        link_core::proto::KIND_PS5
    }
    fn default_name(&self) -> String {
        "PS5".into()
    }
    fn serve(&self) -> bool {
        true
    }
}

static LINK: OnceLock<Embedded> = OnceLock::new();
static STARTING: Mutex<()> = Mutex::new(());

unsafe fn text(pointer: *const c_char) -> Option<String> {
    if pointer.is_null() {
        return None;
    }
    CStr::from_ptr(pointer).to_str().ok().map(str::to_string)
}

/// Starts Orbit Link with its files in `data_dir`, reconnecting if it was set
/// up before. Returns 0 once running (also when it already was), -1 if not.
///
/// # Safety
/// `data_dir` must be a NUL-terminated string.
#[no_mangle]
pub unsafe extern "C" fn orbit_link_start(data_dir: *const c_char) -> c_int {
    let _starting = STARTING.lock().unwrap();
    if LINK.get().is_some() {
        return 0;
    }
    let Some(dir) = text(data_dir) else { return -1 };
    // A panic ends the whole helper (panic=abort); keep its message in the log.
    std::panic::set_hook(Box::new(|info| link_core::log!("panic: {info}")));
    match Embedded::open(Arc::new(Ps5 { dir: PathBuf::from(dir) })) {
        Ok(link) => {
            let _ = LINK.set(link);
            0
        }
        Err(_) => -1,
    }
}

/// Runs an action (`status`, `setup`, `invite`, `leave`, ...) with `pairs`
/// name/value pairs in `fields` (name, value, name, value, ...). Returns the
/// JSON answer, to be released with [`orbit_link_free`], or NULL if Orbit
/// Link has not started.
///
/// # Safety
/// `action` and the `2 * pairs` strings in `fields` must be NUL-terminated.
#[no_mangle]
pub unsafe extern "C" fn orbit_link_call(action: *const c_char, fields: *const *const c_char, pairs: usize) -> *mut c_char {
    let Some(link) = LINK.get() else { return std::ptr::null_mut() };
    let action = text(action).unwrap_or_default();
    let mut list = Vec::with_capacity(pairs);
    for index in 0..pairs {
        if fields.is_null() {
            break;
        }
        let name = text(*fields.add(2 * index)).unwrap_or_default();
        let value = text(*fields.add(2 * index + 1)).unwrap_or_default();
        list.push((name, value));
    }
    let answer = link.call(&action, &list).to_string();
    CString::new(answer).map_or(std::ptr::null_mut(), CString::into_raw)
}

/// Releases an answer from [`orbit_link_call`].
///
/// # Safety
/// `answer` must come from `orbit_link_call` and not be released twice.
#[no_mangle]
pub unsafe extern "C" fn orbit_link_free(answer: *mut c_char) {
    if !answer.is_null() {
        drop(CString::from_raw(answer));
    }
}

/// 1 if a connection from local `port` was made by Orbit Link for another
/// device in the network, so the helper does not treat it as the console's
/// own browser.
#[no_mangle]
pub extern "C" fn orbit_link_is_tunnel(port: c_ushort) -> c_int {
    link_core::node::tcp::is_tunnel_port(port) as c_int
}
