const COMMANDS: &[&str] = &[
    "get_download_folder",
    "choose_download_folder",
    "download_mp3",
    "get_download_status",
];

fn main() {
    tauri_plugin::Builder::new(COMMANDS)
        .android_path("android")
        .build();
}
