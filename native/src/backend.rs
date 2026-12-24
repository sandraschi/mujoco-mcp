use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::Duration;

use tauri::path::BaseDirectory;
use tauri::{AppHandle, Emitter, Manager};

pub struct BackendProcess(pub Mutex<Option<Child>>);

// -- PER-REPO: Customize these constants --
const BACKEND_NAME: &str = "mujoco-mcp-backend.exe";
// The installed app has its own port, so it runs beside the dev server on 11046. Under
// `tauri dev` the page comes from Vite, whose proxy goes to 11046.
const BACKEND_PORT: u16 = if tauri::is_dev() { 11046 } else { 11324 };
const BACKEND_TAG: &str = "mujoco-mcp-backend-x86_64-pc-windows-msvc.exe";
const ENV_PORT: &str = "MUJOCO_MCP_PORT";
const ENV_HOST: &str = "MUJOCO_MCP_HOST";
const ENV_TAURI: &str = "MUJOCO_MCP_TAURI";
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn dev_backend_path() -> Option<PathBuf> {
    if !cfg!(debug_assertions) {
        return None;
    }
    let path = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("binaries")
        .join(BACKEND_TAG);
    path.exists().then_some(path)
}

fn log_line(app: &AppHandle, message: &str) {
    eprintln!("[backend] {message}");
    if let Ok(dir) = app.path().app_log_dir() {
        let _ = fs::create_dir_all(&dir);
        let log_path = dir.join("backend-spawn.log");
        if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(log_path) {
            let _ = writeln!(file, "{message}");
        }
    }
}

fn resolve_bundled_backend(app: &AppHandle) -> Result<PathBuf, String> {
    let mut tried = Vec::new();

    // Only from resources/: a copy next to the app's exe is a stale leftover.
    let resources_path = format!("resources/{BACKEND_NAME}");
    if let Ok(path) = app.path().resolve(&resources_path, BaseDirectory::Resource) {
        tried.push(path.display().to_string());
        if path.exists() {
            return Ok(path);
        }
    }

    if let Ok(dir) = app.path().executable_dir() {
        let path = dir.join("resources").join(BACKEND_NAME);
        tried.push(path.display().to_string());
        if path.exists() {
            return Ok(path);
        }
    }

    Err(format!("bundled backend missing from resources (tried: {})", tried.join("; ")))
}

fn install_dir_from_backend(path: &PathBuf) -> PathBuf {
    if let Some(parent) = path.parent() {
        if parent
            .file_name()
            .is_some_and(|name| name.eq_ignore_ascii_case("resources"))
        {
            if let Some(install_dir) = parent.parent() {
                return install_dir.to_path_buf();
            }
        }
        return parent.to_path_buf();
    }
    PathBuf::from(".")
}

pub fn materialize_backend(app: &AppHandle) -> Result<PathBuf, String> {
    if let Some(dev_path) = dev_backend_path() {
        log_line(app, &format!("using dev backend: {}", dev_path.display()));
        return Ok(dev_path);
    }

    let bundled = resolve_bundled_backend(app)?;
    log_line(app, &format!("using bundled backend: {}", bundled.display()));
    // Strip Windows extended-length prefix
    let s = bundled.to_string_lossy().to_string();
    let clean = s.strip_prefix("\\\\?\\").map(PathBuf::from).unwrap_or(bundled.clone());
    Ok(clean)
}

/// Runs a PowerShell command without flashing a console window; returns its stdout.
fn powershell(script: &str) -> String {
    let mut command = Command::new("powershell.exe");
    command
        .args(["-NoProfile", "-Command", script])
        .stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }
    command
        .output()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
        .unwrap_or_default()
}

/// True when a healthy mujoco-mcp backend answers on `port` (another window's backend,
/// or the dev server under `tauri dev`). It must be ours: any other program's 200 does not count.
fn our_backend_answers(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(500)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
    let request =
        format!("GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut reply = Vec::new();
    let _ = stream.take(64 * 1024).read_to_end(&mut reply);
    let reply = String::from_utf8_lossy(&reply);
    reply.split_whitespace().nth(1) == Some("200")
        && reply.contains("\"server\":\"mujoco-mcp\"")
}

fn port_is_free(port: u16) -> bool {
    TcpListener::bind(("127.0.0.1", port)).is_ok()
}

/// Frees `port` by ending this app's own leftovers, and only those. Whatever else holds the
/// port is left alone and named in the error: killing the port's owner once took down Docker
/// (TAURI_PRODUCTION_PITFALLS 14 and 15).
fn free_port(port: u16) -> Result<(), String> {
    if port_is_free(port) {
        return Ok(());
    }
    // This runs inside the app: leave its own process out of the kill by image name, or the
    // app ends itself at every start (TAURI_PRODUCTION_PITFALLS 16 #8).
    let own_pid = std::process::id();
    powershell(&format!(
        "Stop-Process -Name 'mujoco-mcp-backend' -Force -ErrorAction SilentlyContinue; \
         Get-Process -Name 'mujoco-mcp-native' -ErrorAction SilentlyContinue \
         | Where-Object Id -ne {own_pid} | Stop-Process -Force -ErrorAction SilentlyContinue"
    ));
    for _ in 0..20 {
        if port_is_free(port) {
            return Ok(());
        }
        thread::sleep(Duration::from_millis(250));
    }
    let holder = powershell(&format!(
        "Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue \
         | Select-Object -ExpandProperty OwningProcess -Unique \
         | ForEach-Object {{ \"$((Get-Process -Id $_ -ErrorAction SilentlyContinue).ProcessName) (pid $_)\" }}"
    ));
    let holder = if holder.is_empty() { "another program" } else { &holder };
    Err(format!("Port {port} is in use by {holder}. Close it, then start the app again."))
}

/// Ends the backend this app started. The packaged backend is a launcher plus the real
/// process, so the whole tree has to go: killing the launcher alone leaves the port held.
pub fn stop_managed_child(state: &BackendProcess) {
    if let Some(mut child) = state.0.lock().unwrap().take() {
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            let _ = Command::new("taskkill.exe")
                .args(["/F", "/T", "/PID", &child.id().to_string()])
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .creation_flags(CREATE_NO_WINDOW)
                .status();
        }
        let _ = child.kill();
        let _ = child.wait();
    }
}

/// Starts the backend. A failure is also written to the log: a windowed app has no stderr.
pub fn spawn_backend(app: AppHandle, state: &BackendProcess) -> Result<String, String> {
    let result = try_spawn_backend(&app, state);
    if let Err(msg) = &result {
        log_line(&app, msg);
    }
    result
}

fn try_spawn_backend(app: &AppHandle, state: &BackendProcess) -> Result<String, String> {
    stop_managed_child(state);
    if our_backend_answers(BACKEND_PORT) {
        let msg = format!("Using the backend already running on port {BACKEND_PORT}");
        log_line(app, &msg);
        return Ok(msg);
    }
    free_port(BACKEND_PORT)?;

    let backend_path = materialize_backend(app)?;
    let workdir = app
        .path()
        .executable_dir()
        .ok()
        .unwrap_or_else(|| install_dir_from_backend(&backend_path));

    log_line(
        app,
        &format!("spawning {} (cwd {}) on port {}",
            backend_path.display(), workdir.display(), BACKEND_PORT),
    );

    let mut command = Command::new(&backend_path);
    command
        .current_dir(&workdir)
        .env(ENV_PORT, BACKEND_PORT.to_string())
        .env(ENV_HOST, "127.0.0.1")
        .env(ENV_TAURI, "1")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = command
        .spawn()
        .map_err(|e| format!("Failed to spawn {}: {e}", backend_path.display()))?;

    let stdout = child.stdout.take();
    let stderr = child.stderr.take();
    state.0.lock().unwrap().replace(child);

    if let Some(out) = stdout {
        let app_handle = app.clone();
        thread::spawn(move || watch_backend_stream(out, app_handle));
    }
    if let Some(err) = stderr {
        let app_handle = app.clone();
        thread::spawn(move || watch_backend_stream(err, app_handle));
    }

    Ok(format!("Backend starting on port {BACKEND_PORT}"))
}

fn watch_backend_stream<R: std::io::Read + Send + 'static>(stream: R, app: AppHandle) {
    let reader = BufReader::new(stream);
    let mut ready = false;
    for line in reader.lines().map_while(Result::ok) {
        log_line(&app, &line);
        if !ready
            && (line.contains("Uvicorn running") || line.contains("Application startup complete"))
        {
            ready = true;
            let _ = app.emit("backend-status", "ready");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A listener on a port the system picks, answering every request with `reply`.
    fn server(reply: &'static str) -> u16 {
        let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        thread::spawn(move || {
            for stream in listener.incoming() {
                let mut stream = stream.unwrap();
                let _ = stream.read(&mut [0u8; 1024]);
                let _ = stream.write_all(reply.as_bytes());
            }
        });
        port
    }

    #[test]
    fn only_a_healthy_mujoco_mcp_counts_as_our_backend() {
        assert!(our_backend_answers(server(
            "HTTP/1.1 200 OK\r\n\r\n{\"status\":\"ok\",\"server\":\"mujoco-mcp\"}"
        )));
        assert!(!our_backend_answers(server(
            "HTTP/1.1 500 Error\r\n\r\n{\"server\":\"mujoco-mcp\"}"
        )));
        assert!(!our_backend_answers(server(
            "HTTP/1.1 200 OK\r\n\r\n{\"server\":\"something-else\"}"
        )));
    }

    #[test]
    fn a_strangers_port_is_reported_and_left_alone() {
        let mut stranger = Command::new("powershell.exe")
            .args([
                "-NoProfile",
                "-Command",
                "$l = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0); $l.Start(); \
                 $l.LocalEndpoint.Port; Start-Sleep 60",
            ])
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut line = String::new();
        BufReader::new(stranger.stdout.take().unwrap())
            .read_line(&mut line)
            .unwrap();
        let port: u16 = line.trim().parse().unwrap();

        let result = free_port(port);
        let alive = stranger.try_wait().unwrap().is_none();
        let _ = stranger.kill();
        let _ = stranger.wait();

        let message = result.unwrap_err();
        assert!(message.contains(&format!("powershell (pid {})", stranger.id())), "{message}");
        assert!(alive, "the program holding the port was killed");
    }

    #[test]
    fn a_free_port_is_free() {
        let port = {
            let listener = TcpListener::bind(("127.0.0.1", 0)).unwrap();
            listener.local_addr().unwrap().port()
        };
        assert_eq!(free_port(port), Ok(()));
    }
}
