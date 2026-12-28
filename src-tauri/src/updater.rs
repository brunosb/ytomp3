use tauri::{AppHandle, Emitter, Manager};

fn paths(app: &AppHandle) -> Result<(std::path::PathBuf, std::path::PathBuf), String> {
    let root = app.path().app_local_data_dir().map_err(|e| e.to_string())?.join("yt-dlp-updates");
    let bundled = app.path().resource_dir().map_err(|e| e.to_string())?.join("bin/yt-dlp.exe");
    Ok((root, bundled))
}

pub fn prepare_for_download(app: &AppHandle) -> Result<crate::tool_updates::Prepared, String> {
    let (root, bundled) = paths(app)?;
    let prepared = crate::tool_updates::prepare(&root, &bundled, false)?;
    if let Some(warning) = &prepared.warning {
        eprintln!("{warning}");
        // The completion/error text also includes this warning; the event is an optional UI hook.
        let _ = app.emit("tool-update-warning", warning);
    }
    Ok(prepared)
}

pub fn start_update(app: AppHandle) {
    std::thread::spawn(move || {
        let result = paths(&app).and_then(|(root, bundled)| crate::tool_updates::prepare(&root, &bundled, true));
        match result {
            Ok(prepared) => if let Some(warning) = prepared.warning {
                eprintln!("Atualização inicial: {warning}");
                let _ = app.emit("tool-update-warning", warning);
            },
            Err(error) => {
                eprintln!("Atualização inicial do yt-dlp não concluída: {error}");
                let _ = app.emit("tool-update-warning", error);
            }
        }
    });
}
