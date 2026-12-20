//! Tauri 2 native Windows desktop shell for SAYRON (Stage 3: Backend & Database).
//!
//! Responsibilities:
//! - Launches the standalone native desktop window.
//! - Generates a per-launch random session token shared strictly in memory with
//!   the local Python + FastAPI backend (`SAYRON_SESSION_TOKEN`).
//! - Configures SQLite, managed files, backups, and logs in per-user LocalAppData.
//! - Cleanly shuts down the spawned backend process when SAYRON exits.

use serde::Serialize;
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;
use tauri::{Manager, RunEvent};
use uuid::Uuid;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const BACKEND_HOST: &str = "127.0.0.1";
const BACKEND_PORT: u16 = 8000;

#[derive(Default)]
struct BackendSupervisor {
    child: Mutex<Option<Child>>,
    session_token: Mutex<String>,
    status_note: Mutex<String>,
}

#[derive(Serialize)]
pub struct DesktopRuntimeInfo {
    pub app_name: &'static str,
    pub version: &'static str,
    pub stage: u8,
    pub os: &'static str,
    pub arch: &'static str,
    pub shell: &'static str,
    pub data_dir: String,
    pub backend_supervised: bool,
    pub backend_note: String,
    pub session_token: Option<String>,
}

fn is_port_listening(host: &str, port: u16) -> bool {
    let addr: SocketAddr = match format!("{host}:{port}").parse() {
        Ok(addr) => addr,
        Err(_) => return false,
    };
    TcpStream::connect_timeout(&addr, Duration::from_millis(250)).is_ok()
}

fn find_backend_dir(app: &tauri::AppHandle) -> Option<PathBuf> {
    if let Ok(resource_dir) = app.path().resource_dir() {
        let bundled = resource_dir.join("backend");
        if bundled.join("app").join("main.py").exists() {
            return Some(bundled);
        }
    }

    if let Ok(cwd) = std::env::current_dir() {
        let dev_candidate = cwd.join("backend");
        if dev_candidate.join("app").join("main.py").exists() {
            return Some(dev_candidate);
        }
        if let Some(parent) = cwd.parent() {
            let parent_candidate = parent.join("backend");
            if parent_candidate.join("app").join("main.py").exists() {
                return Some(parent_candidate);
            }
        }
    }

    None
}

fn find_python_executable(backend_dir: &PathBuf) -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        let venv_python = backend_dir.join(".venv").join("Scripts").join("python.exe");
        if venv_python.exists() {
            return venv_python;
        }
        PathBuf::from("python")
    }

    #[cfg(not(target_os = "windows"))]
    {
        let venv_python = backend_dir.join(".venv").join("bin").join("python");
        if venv_python.exists() {
            return venv_python;
        }
        PathBuf::from("python3")
    }
}

fn try_spawn_backend(app: &tauri::AppHandle, supervisor: &BackendSupervisor) {
    if is_port_listening(BACKEND_HOST, BACKEND_PORT) {
        if let Ok(mut note) = supervisor.status_note.lock() {
            *note = "Connected to existing local backend on 127.0.0.1:8000".to_string();
        }
        return;
    }

    let backend_dir = match find_backend_dir(app) {
        Some(dir) => dir,
        None => {
            if let Ok(mut note) = supervisor.status_note.lock() {
                *note = "Local backend folder not found next to desktop executable.".to_string();
            }
            return;
        }
    };

    let python = find_python_executable(&backend_dir);
    let data_dir = app
        .path()
        .app_local_data_dir()
        .unwrap_or_else(|_| backend_dir.join("..").join("data"));
    let db_path = data_dir.join("sayron.db");
    let log_file = data_dir.join("logs").join("sayron-backend.log");
    let files_dir = data_dir.join("managed_files");
    let backups_dir = data_dir.join("backups");
    let token = format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple());

    let mut command = Command::new(&python);
    command
        .current_dir(&backend_dir)
        .args([
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            BACKEND_HOST,
            "--port",
            &BACKEND_PORT.to_string(),
        ])
        .env("SAYRON_DATA_DIR", &data_dir)
        .env("SAYRON_DB_PATH", &db_path)
        .env("SAYRON_LOG_FILE", &log_file)
        .env("SAYRON_FILES_DIR", &files_dir)
        .env("SAYRON_BACKUPS_DIR", &backups_dir)
        .env("SAYRON_SESSION_TOKEN", &token)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    #[cfg(target_os = "windows")]
    command.creation_flags(CREATE_NO_WINDOW);

    match command.spawn() {
        Ok(child) => {
            if let Ok(mut slot) = supervisor.child.lock() {
                *slot = Some(child);
            }
            if let Ok(mut tok_slot) = supervisor.session_token.lock() {
                *tok_slot = token;
            }
            if let Ok(mut note) = supervisor.status_note.lock() {
                *note = format!("Managed by Tauri 2 ({})", python.display());
            }
        }
        Err(err) => {
            if let Ok(mut note) = supervisor.status_note.lock() {
                *note = format!(
                    "Could not auto-start local backend via {}: {}",
                    python.display(),
                    err
                );
            }
        }
    }
}

fn stop_backend(supervisor: &BackendSupervisor) {
    if let Ok(mut slot) = supervisor.child.lock() {
        if let Some(mut child) = slot.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

#[tauri::command]
fn get_desktop_runtime_info(
    app: tauri::AppHandle,
    supervisor: tauri::State<'_, BackendSupervisor>,
) -> DesktopRuntimeInfo {
    let data_dir = app
        .path()
        .app_local_data_dir()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_else(|_| "unknown".to_string());

    let backend_supervised = supervisor
        .child
        .lock()
        .map(|slot| slot.is_some())
        .unwrap_or(false);

    let backend_note = supervisor
        .status_note
        .lock()
        .map(|note| note.clone())
        .unwrap_or_default();

    let session_token = supervisor
        .session_token
        .lock()
        .ok()
        .filter(|tok| !tok.is_empty())
        .map(|tok| tok.clone());

    DesktopRuntimeInfo {
        app_name: "SAYRON",
        version: env!("CARGO_PKG_VERSION"),
        stage: 3,
        os: std::env::consts::OS,
        arch: std::env::consts::ARCH,
        shell: "tauri-2",
        data_dir,
        backend_supervised,
        backend_note,
        session_token,
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .manage(BackendSupervisor::default())
        .setup(|app| {
            let supervisor = app.state::<BackendSupervisor>();
            try_spawn_backend(app.handle(), &supervisor);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![get_desktop_runtime_info])
        .build(tauri::generate_context!())
        .expect("Failed to build SAYRON Tauri 2 Windows desktop application");

    app.run(|app_handle, event| {
        if matches!(event, RunEvent::Exit | RunEvent::ExitRequested { .. }) {
            let supervisor = app_handle.state::<BackendSupervisor>();
            stop_backend(&supervisor);
        }
    });
}
