#![windows_subsystem = "windows"]
use std::{
    io::{BufRead, BufReader},
    os::windows::process::CommandExt,
    process::{Child, Command, Stdio},
};
use tauri::{WebviewUrl, WebviewWindowBuilder};

struct Worker(Child);
impl Drop for Worker {
    fn drop(&mut self) {
        // Closing the sidecar's stdin triggers graceful shutdown.
        drop(self.0.stdin.take());
    }
}
fn main() {
    tauri::Builder::default()
        .setup(|app| {
            let bin = std::env::current_exe()?.with_file_name("PocketRavenHost.exe");
            let mut worker = Worker(
                Command::new(bin)
                    .arg("--sidecar")
                    .stdin(Stdio::piped())
                    .stdout(Stdio::piped())
                    .creation_flags(0x08000000)
                    .spawn()?,
            );
            let mut url = String::new();
            BufReader::new(worker.0.stdout.take().unwrap()).read_line(&mut url)?;
            let url: tauri::Url = url.trim().parse()?;
            if url.host_str() != Some("127.0.0.1") || url.scheme() != "http" {
                return Err("Invalid host".into());
            }
            let origin = url.origin();
            let window = WebviewWindowBuilder::new(app, "raven", WebviewUrl::External(url))
                .title("口袋渡鸦")
                .inner_size(1180., 800.)
                .min_inner_size(760., 530.)
                .on_navigation(move |next| next.origin() == origin)
                .build()?;
            window.on_window_event(move |event| {
                if matches!(event, tauri::WindowEvent::Destroyed) {
                    let _ = &worker;
                }
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("PocketRaven failed");
}
