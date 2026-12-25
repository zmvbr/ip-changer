use std::net::TcpStream;
use std::path::PathBuf;
use std::process::Command;
use std::time::Duration;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

const DAEMON_ADDR: &str = "127.0.0.1:48123";
const CREATE_NO_WINDOW: u32 = 0x08000000;

fn daemon_is_alive() -> bool {
    TcpStream::connect_timeout(&DAEMON_ADDR.parse().unwrap(), Duration::from_millis(250)).is_ok()
}

fn find_project_dir() -> Option<PathBuf> {
    if let Ok(exe) = std::env::current_exe() {
        let mut dir = exe.parent().map(|p| p.to_path_buf());
        for _ in 0..6 {
            if let Some(d) = dir {
                if d.join("daemon.py").is_file() {
                    return Some(d);
                }
                dir = d.parent().map(|p| p.to_path_buf());
            } else {
                break;
            }
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        if cwd.join("daemon.py").is_file() {
            return Some(cwd);
        }
    }
    None
}

fn find_python() -> String {
    #[cfg(target_os = "windows")]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            for ver in ["Python313", "Python312", "Python311", "Python310"] {
                let candidate = PathBuf::from(&local)
                    .join("Programs")
                    .join("Python")
                    .join(ver)
                    .join("pythonw.exe");
                if candidate.is_file() {
                    return candidate.to_string_lossy().to_string();
                }
            }
        }
    }
    "python".to_string()
}

fn ensure_daemon_running() {
    if daemon_is_alive() {
        return;
    }
    if let Some(project_dir) = find_project_dir() {
        let python = find_python();
        let mut cmd = Command::new(python);
        cmd.arg("daemon.py").current_dir(&project_dir);
        #[cfg(target_os = "windows")]
        cmd.creation_flags(CREATE_NO_WINDOW);
        let _ = cmd.spawn();

        // Wait briefly so the UI loads immediately with live telemetry
        for _ in 0..15 {
            if daemon_is_alive() {
                break;
            }
            std::thread::sleep(Duration::from_millis(150));
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Launch detached background daemon so closing the window KEEPS Tor & IP active!
    ensure_daemon_running();

    tauri::Builder::default()
        .run(tauri::generate_context!())
        .expect("error while running IP Changer desktop application");
}
