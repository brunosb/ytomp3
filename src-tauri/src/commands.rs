use std::{fs, path::{Path, PathBuf}, process::Command};
use tauri::{AppHandle, Manager};
use crate::{tool_updates, updater};

fn settings_path(app: &AppHandle) -> Result<PathBuf, String> { Ok(app.path().app_local_data_dir().map_err(|e| e.to_string())?.join("settings.json")) }
fn default_folder() -> PathBuf { dirs::download_dir().unwrap_or_else(|| std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))) }
fn tool(app: &AppHandle, name: &str) -> Result<PathBuf, String> {
    // yt-dlp is intentionally excluded: only prepare_for_download may select its executable.
    if !matches!(name, "ffmpeg.exe" | "qjs.exe") { return Err("Componente desconhecido.".into()); }
    let bundled = app.path().resource_dir().map_err(|e| e.to_string())?.join("bin").join(name);
    if bundled.is_file() { return Ok(bundled); }
    Err(format!("Componente {name} não encontrado. Reinstale o YToMP3."))
}

#[tauri::command]
pub fn get_download_folder(app: AppHandle) -> Result<String, String> {
    let path = settings_path(&app)?;
    if let Ok(text) = fs::read_to_string(path) { if let Ok(value) = serde_json::from_str::<String>(&text) { return Ok(value); } }
    Ok(default_folder().to_string_lossy().into_owned())
}

#[tauri::command]
pub fn set_download_folder(app: AppHandle, path: String) -> Result<(), String> {
    let target = PathBuf::from(&path);
    if !target.is_dir() { return Err("A pasta selecionada não existe.".into()); }
    let file = settings_path(&app)?;
    if let Some(parent) = file.parent() { fs::create_dir_all(parent).map_err(|e| e.to_string())?; }
    fs::write(file, serde_json::to_string(&path).map_err(|e| e.to_string())?).map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn download_mp3(app: AppHandle, url: String, output_dir: String) -> Result<String, String> {
    // Do not block the Tauri UI while waiting for an updater/download in another instance.
    tauri::async_runtime::spawn_blocking(move || download_blocking(app, url, output_dir))
        .await.map_err(|e| format!("A tarefa de download foi interrompida: {e}"))?
}

fn download_blocking(app: AppHandle, url: String, output_dir: String) -> Result<String, String> {
    let parsed = url::Url::parse(&url).map_err(|_| "Link inválido do YouTube.".to_string())?;
    if !matches!(parsed.scheme(), "https" | "http") || !matches!(parsed.host_str(), Some("youtube.com" | "www.youtube.com" | "m.youtube.com" | "youtu.be")) {
        return Err("Informe uma URL válida do YouTube.".into());
    }
    let output = Path::new(&output_dir);
    if !output.is_dir() { return Err("A pasta de destino não existe.".into()); }
    let ffmpeg = tool(&app, "ffmpeg.exe")?;
    let quickjs = tool(&app, "qjs.exe")?;
    // Held until the supervised yt-dlp process AND all child processes have exited.
    let prepared = updater::prepare_for_download(&app)?;
    let result = (|| {
        let quickjs = tool_updates::quickjs_argument(&quickjs)?;
        let template = output.join("%(title)s.%(ext)s");
        let mut command = Command::new(&prepared.runtime.path);
        command.args([
            "--ignore-config", "--no-plugin-dirs", "--no-update", "--no-remote-components",
            "--no-js-runtimes", "--js-runtimes", &quickjs,
            "--no-playlist", "--no-progress", "--socket-timeout", "30", "--retries", "3",
            "--fragment-retries", "3", "-x", "--audio-format", "mp3", "--audio-quality", "0",
            "--ffmpeg-location", ffmpeg.parent().unwrap_or(output).to_string_lossy().as_ref(),
            "-o", template.to_string_lossy().as_ref(), "--", &url,
        ]);
        let result = tool_updates::run_download(&mut command)?;
        if !result.status.success() {
            let error = String::from_utf8_lossy(&result.stderr).trim().to_owned();
            return Err(if error.is_empty() { format!("O yt-dlp terminou com {}.", result.status) } else { error });
        }
        Ok("MP3 salvo com sucesso".to_owned())
    })();
    // Warnings must survive both a successful offline fallback and a subsequent download error.
    match (result, prepared.warning.as_deref()) {
        (Ok(message), Some(warning)) => Ok(format!("{message}\nAviso: {warning}")),
        (Err(error), Some(warning)) => Err(format!("{error}\nAviso: {warning}")),
        (result, None) => result,
    }
}
