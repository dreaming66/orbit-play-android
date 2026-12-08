use std::ffi::{CStr, CString};
use std::os::raw::{c_char, c_int};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use link_core::app::{Embedded, Platform};
use link_core::proto::KIND_COMPUTER;
use serde_json::{json, Value};

struct AndroidHost {
    data: PathBuf,
    name: String,
}

impl Platform for AndroidHost {
    fn notify(&self, message: &str) {
        link_core::log!("android: {message}");
    }

    fn data_dir(&self) -> PathBuf {
        self.data.clone()
    }

    fn kind(&self) -> &'static str {
        KIND_COMPUTER
    }

    fn default_name(&self) -> String {
        if self.name.is_empty() {
            "Android".to_string()
        } else {
            self.name.clone()
        }
    }

    fn serve(&self) -> bool {
        false
    }
}

static INSTANCE: Mutex<Option<Embedded>> = Mutex::new(None);
static LAST_ERROR: Mutex<Option<String>> = Mutex::new(None);

fn set_error(err: String) {
    if let Ok(mut guard) = LAST_ERROR.lock() {
        *guard = Some(err);
    }
}

fn cstr_to_string(ptr: *const c_char) -> Option<String> {
    if ptr.is_null() {
        return None;
    }
    unsafe { CStr::from_ptr(ptr).to_str().ok().map(|s| s.to_string()) }
}

fn alloc_cstring(text: &str) -> *mut c_char {
    match CString::new(text) {
        Ok(c) => c.into_raw(),
        Err(_) => CString::new("{}").unwrap().into_raw(),
    }
}

#[no_mangle]
pub extern "C" fn orbit_link_android_start(
    data_dir: *const c_char,
    device_name: *const c_char,
) -> c_int {
    let Some(dir) = cstr_to_string(data_dir) else {
        set_error("Invalid data_dir".to_string());
        return -1;
    };
    let name = cstr_to_string(device_name).unwrap_or_else(|| "Android".to_string());

    let Ok(mut guard) = INSTANCE.lock() else {
        set_error("Lock poisoned".to_string());
        return -1;
    };
    if guard.is_some() {
        return 0;
    }

    let host = Arc::new(AndroidHost {
        data: PathBuf::from(dir),
        name,
    });
    match Embedded::open(host) {
        Ok(embedded) => {
            *guard = Some(embedded);
            0
        }
        Err(e) => {
            set_error(e);
            -1
        }
    }
}

#[no_mangle]
pub extern "C" fn orbit_link_android_is_running() -> c_int {
    match INSTANCE.lock() {
        Ok(guard) => if guard.is_some() { 1 } else { 0 },
        Err(_) => 0,
    }
}

#[no_mangle]
pub extern "C" fn orbit_link_android_last_error() -> *mut c_char {
    let msg = LAST_ERROR
        .lock()
        .ok()
        .and_then(|g| g.clone())
        .unwrap_or_default();
    alloc_cstring(&msg)
}

#[no_mangle]
pub extern "C" fn orbit_link_android_call(
    action: *const c_char,
    fields_json: *const c_char,
) -> *mut c_char {
    let Some(action_str) = cstr_to_string(action) else {
        return alloc_cstring(&json!({"ok": false, "error": "Invalid action"}).to_string());
    };

    let mut fields: Vec<(String, String)> = Vec::new();
    if let Some(json_str) = cstr_to_string(fields_json) {
        if let Ok(Value::Object(map)) = serde_json::from_str::<Value>(&json_str) {
            for (k, v) in map {
                let text = match v {
                    Value::String(s) => s,
                    Value::Number(n) => n.to_string(),
                    Value::Bool(b) => b.to_string(),
                    _ => continue,
                };
                fields.push((k, text));
            }
        }
    }

    // Drop lock before blocking on server calls? Embedded::call uses internal Mutexes,
    // and we don't hold INSTANCE lock across network calls if we clone or lock briefly?
    // Wait: Embedded is not Clone, so let's only stop while not calling, or lock INSTANCE.
    let embedded = {
        let Ok(guard) = INSTANCE.lock() else {
            return alloc_cstring(&json!({"ok": false, "error": "Lock poisoned"}).to_string());
        };
        let Some(embedded) = guard.as_ref() else {
            return alloc_cstring(&json!({"ok": false, "error": "Orbit Link is not running."}).to_string());
        };
        embedded.clone()
    };
    let value = embedded.call(&action_str, &fields);
    alloc_cstring(&value.to_string())
}

#[no_mangle]
pub extern "C" fn orbit_link_android_stop() {
    if let Ok(mut guard) = INSTANCE.lock() {
        if let Some(embedded) = guard.take() {
            embedded.shutdown();
        }
    }
}

#[no_mangle]
pub extern "C" fn orbit_link_android_free_str(ptr: *mut c_char) {
    if !ptr.is_null() {
        unsafe {
            let _ = CString::from_raw(ptr);
        }
    }
}
