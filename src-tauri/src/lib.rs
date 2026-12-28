#[cfg(not(target_os = "android"))]
mod commands;
#[cfg(not(target_os = "android"))]
mod updater;
#[cfg(not(target_os = "android"))]
mod tool_updates;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
  let builder = tauri::Builder::default();

  #[cfg(not(target_os = "android"))]
  let builder = builder
    .plugin(tauri_plugin_dialog::init())
    .setup(|app| { updater::start_update(app.handle().clone()); Ok(()) })
    .invoke_handler(tauri::generate_handler![
      commands::get_download_folder, commands::set_download_folder, commands::download_mp3
    ]);

  #[cfg(target_os = "android")]
  let builder = builder.plugin(tauri_plugin_mobile_download::init());

  builder.run(tauri::generate_context!()).expect("error while running YToMP3");
}
