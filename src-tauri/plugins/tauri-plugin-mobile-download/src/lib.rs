//! Android-only local MP3 extraction. No desktop process code is replaced.
use serde::{de::DeserializeOwned, Deserialize, Serialize};
use tauri::{plugin::TauriPlugin, AppHandle, Runtime};
#[cfg(target_os = "android")]
use tauri::{plugin::PluginHandle, Manager};

#[cfg(target_os = "android")]
struct MobileDownload<R: Runtime>(PluginHandle<R>);

#[derive(Deserialize)]
struct NativeValue<T> {
    value: T,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct DownloadPayload {
    url: String,
    output_dir: String,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum DownloadState {
    Idle,
    Downloading,
    Done,
    Error,
}

#[derive(Debug, Serialize, Deserialize)]
struct DownloadStatus {
    state: DownloadState,
    message: String,
    progress: Option<f64>,
}

/// Tauri's native bridge waits synchronously for an Android callback. Never block
/// the event loop or async executor, especially while the user is in the SAF picker.
async fn mobile_call<R, T, P>(app: AppHandle<R>, command: &'static str, payload: P) -> Result<T, String>
where
    R: Runtime,
    T: DeserializeOwned + Send + 'static,
    P: Serialize + Send + 'static,
{
    #[cfg(target_os = "android")]
    {
        tauri::async_runtime::spawn_blocking(move || {
            app.state::<MobileDownload<R>>()
                .inner()
                .0
                .run_mobile_plugin(command, payload)
                .map_err(|error| error.to_string())
        })
        .await
        .map_err(|error| error.to_string())?
    }
    #[cfg(not(target_os = "android"))]
    {
        let _ = (app, command, payload);
        Err("The mobile download plugin is available only on Android.".into())
    }
}

#[tauri::command]
async fn get_download_folder<R: Runtime>(app: AppHandle<R>) -> Result<String, String> {
    let result: NativeValue<String> = mobile_call(app, "getDownloadFolder", ()).await?;
    Ok(result.value)
}

#[tauri::command]
async fn choose_download_folder<R: Runtime>(app: AppHandle<R>) -> Result<Option<String>, String> {
    let result: NativeValue<Option<String>> = mobile_call(app, "chooseDownloadFolder", ()).await?;
    Ok(result.value)
}

#[tauri::command(rename_all = "camelCase")]
async fn download_mp3<R: Runtime>(
    app: AppHandle<R>,
    url: String,
    output_dir: String,
) -> Result<String, String> {
    let result: NativeValue<String> = mobile_call(
        app,
        "downloadMp3",
        DownloadPayload { url, output_dir },
    )
    .await?;
    Ok(result.value)
}

#[tauri::command]
async fn get_download_status<R: Runtime>(app: AppHandle<R>) -> Result<DownloadStatus, String> {
    mobile_call(app, "getDownloadStatus", ()).await
}

pub fn init<R: Runtime>() -> TauriPlugin<R> {
    tauri::plugin::Builder::new("mobile-download")
        .invoke_handler(tauri::generate_handler![
            get_download_folder,
            choose_download_folder,
            download_mp3,
            get_download_status,
        ])
        .setup(|_app, _api| {
            #[cfg(target_os = "android")]
            {
                let handle = _api.register_android_plugin("com.bruno.ytomp3.download", "MobileDownloadPlugin")?;
                _app.manage(MobileDownload(handle));
            }
            Ok(())
        })
        .build()
}
