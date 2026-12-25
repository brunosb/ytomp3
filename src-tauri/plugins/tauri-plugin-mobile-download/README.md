# Android local download plugin

Local Tauri 2 plugin for YTOMP3. It does not change the Windows backend. The original repository license metadata is unchanged; see the bundled third-party notice for dependency licenses. Android 26+; ARM64 is the primary release target.

## Public API

Call these through `@tauri-apps/api/core`:

```ts
invoke<string>('plugin:mobile-download|get_download_folder')
// Persisted SAF tree URI, or '' when never selected.
invoke<string | null>('plugin:mobile-download|choose_download_folder')
// Android ACTION_OPEN_DOCUMENT_TREE; cancellation is null, not an error.
invoke<string>('plugin:mobile-download|download_mp3', { url, outputDir })
// Resolves to a UUID after the foreground service is submitted, not after extraction.
invoke<{ state: 'idle' | 'downloading' | 'done' | 'error'; message: string; progress: number | null }>(
  'plugin:mobile-download|get_download_status'
)
```

The Rust bridge unwraps native `{value: ...}` responses; they are NOT exposed to the UI. Status has exactly the three documented fields. Progress is 0–100 for known download progress and null during preparation/conversion/export. Download progress reaching 100 does not mean conversion or completion: only `state: done` means the output stream closed and success was persisted. Explicit `post_process` output events enter conversion and clear progress immediately, even within the progress throttle window. The last status survives WebView/activity reloads. Start rejection is a rejected invoke; later initialization/extractor/network/export failure is persisted as `error`.

Only exact `youtube.com`, `www.youtube.com`, `m.youtube.com`, `music.youtube.com` and `youtu.be` hosts are accepted. Only HTTP(S), absent credentials, absent/default ports, and a single 11-character video ID from watch/short/live/embed URLs are allowed. URLs are canonicalized to an HTTPS watch URL, discarding playlist/redirect/tracking query parameters. The native policy intentionally rejects channel/playlist-only URLs even if the frontend accepts the hostname. Caller-supplied engine flags are never accepted.

## Integration

- Android-only root Cargo dependency: `tauri-plugin-mobile-download = { path = "plugins/tauri-plugin-mobile-download" }`.
- Android-only builder registration: `.plugin(tauri_plugin_mobile_download::init())`.
- Capability: `mobile-download:default`. `build.rs` generates per-command allow/deny ACLs.
- Kotlin namespace: `com.bruno.ytomp3.download`; native registration class: `MobileDownloadPlugin`.
- Tauri CLI 2.12.4's upstream plugin template was checked: compile SDK 37, Java/Kotlin JVM 1.8, modern `compilerOptions`, `implementation(project(":tauri-android"))`. The generated app owns AGP/Kotlin/Gradle/JDK/NDK versions and AndroidX repository setup.
- **The final app module must also set `packaging.jniLibs.useLegacyPackaging = true`.** The plugin requests this and merges `android:extractNativeLibs="true"`, but app-level packaging is decisive. Python, QuickJS, FFmpeg and FFprobe must be executable files in `nativeLibraryDir`, not APK-only entries.
- Set the app minimum SDK to 26. No broad storage permission, legacy external-storage mode or all-files access is needed.
- Limit the release app ABI to ARM64 unless additional ABIs are explicitly built/tested. The dependency AARs contain other ABIs too.
- Publish the included notices in the app's About/licenses UI. Assets under `mobile-download-licenses/` are packaged in the Android library; include the corresponding sources/build scripts and all actual transitive notices when distributing an APK. A license text alone is not a corresponding-source offer.

## Engine and lifecycle

Pinned, published Maven artifacts (metadata and POMs checked):

```
io.github.junkfood02.youtubedl-android:library:0.18.1
io.github.junkfood02.youtubedl-android:ffmpeg:0.18.1
```

Upstream tag `0.18.1` is commit `d725d5c9a18c3a99a13ee0308bf78275dc310760`. This plugin uses `YoutubeDL.init(context)` and `FFmpeg.init(context)` only to unpack the pinned runtimes; it does NOT call upstream execute/cancel. Its own positional argument list includes the bundled QuickJS path via `--js-runtimes quickjs:.../libqjs.so` and the exact FFmpeg executable path. No separate system Node/Deno installation or `--remote-components` option is needed for this pinned bundle.

**Runtime provenance checked without downloading native archives:** HTTP range reads of the bundled ZIP central directories, plus the tiny version-source entries, verified Python `python3.12/` paths, yt-dlp `2025.11.12`, `yt_dlp_ejs` `0.3.1`, and both EJS solver JavaScript files. Upstream's Python bump commit is `ed17169174832cbdd3839f7f5d5b35c9cc72e85f` (Python 3.12.11); its older README saying Python 3.8 is stale. This is a pinned 2025 extractor snapshot, not a claim that extraction still works against every current YouTube change. There is deliberately no executable self-update or hidden background download. Ship reviewed dependency/runtime updates in an APK.

Published AAR central directories independently verified these **exact ARM64 basenames**:

- `library`: `libpython.so`, `libpython.zip.so`, `libqjs.so`.
- `ffmpeg`: `libffmpeg.so`, `libffmpeg.zip.so`, `libffprobe.so`.

**`libpython.zip.so` and `libffmpeg.zip.so` are ZIP data containers, NOT ELF executables.** Package checks must require them but must not apply ELF architecture/alignment checks to them. Check the ordinary `.so` files and the app's `libytomp3_lib.so` as ELF. No complete AAR/native archive was fetched locally.

Each request persists `downloading` before returning its job ID. One process-wide active slot rejects concurrent starts, including during cancellation cleanup. A non-exported `START_NOT_STICKY` foreground service owns the worker thread, OS process group and visible notification with Stop action. Android 35+ uses `dataSync|mediaProcessing`; earlier supported versions use dataSync. Android's type timeout and a 30-minute app cap stop the service. An atomic pending-start guard covers permission prompting through asynchronous service submission, rejecting duplicates before they can replace Tauri's permission callback. Validation, denial, start failure and successful submission release the guard. Notification permission/channel enablement is required before accepting a job. Activity destruction does not own or cancel the service; a killed process is reported as interrupted/error at the next status read, never automatically restarted.

The service uses `--ignore-config --no-playlist --extract-audio --audio-format mp3 --audio-quality 0`, private UUID-scoped output, bounded retries/socket timeouts, restricted/length-limited filenames and no overwriting. It exports exactly one nonempty MP3 into the persisted user-selected SAF tree. Both streams close with `use`; partial SAF output is deleted on error/cancellation, or its URI remains journaled if the provider is unavailable. A process-restart status read does not contact a possibly offline document provider; partial cleanup is retried before admitting the next explicit job. A folder change first acquires/validates the proposed grant, then cleans the existing journal, then persists the new folder and releases the old grant. If cleanup is offline/fails, the change is rejected and the old folder/grant/journal remain intact. Reselecting the old folder can restore an externally revoked grant. Provider I/O uses a separate admission lock, never the state monitor; state queries use a separate read executor. Cache deletion walks exactly the validated job child without following symbolic links. Failed cache cleanup is retried before another job replaces the recovery pointer.

### Cancellation ownership

The service launches `/system/bin/toybox setsid /system/bin/sh -c <static-script>` with all variable values passed as arguments, never interpolated shell text. The shell writes its actual PID to a private job file, then blocks in builtin `read`. No engine payload can execute until the worker verifies a process group named by that PID using public `Os.kill(-pid, 0)` and writes `GO` to stdin. `Os.getpgid` is hidden in Android 26; no hidden-API reflection or `/proc` scanning is used. An absent/unsupported setsid fails closed before GO, with a bounded handshake.

Stop/timeout interrupts the worker; the worker itself sends group TERM, escalates to group KILL, reaps its root and requires group absence (ESRCH) before cache deletion or active-slot release. This also runs on normal exit to catch leftover descendants. Until GO, closing stdin/terminating the gated launcher cannot start any payload. A merged output drainer bounds lines/tail memory and join waits; reader failures propagate. If termination cannot be confirmed, status explicitly reports quarantine, the cache and active slot remain retained, and Android Settings force-stop is required before restarting. Closing/reopening a WebView is not a force-stop.

### Remaining release gates

- Compile Rust/Kotlin and run the JVM suite remotely. No native compiler/JDK/SDK exists in the local environment; source guards are NOT compilation evidence.
- Verify extraction/conversion/export with an explicitly authorized, non-protected test clip on a real ARM64 device, including SAF cancellation/revocation, a failed provider, notification denial, duplicate starts, Stop, app backgrounding, process kill and reload. No remote media was used here.
- Verify current runtime/extractor compatibility, APK install behavior, FFprobe discovery and native-library 16-KiB alignment/device support. Maven availability does not prove these.
- Verify the process-group protocol on actual supported Android versions/OEMs, including Stop during QuickJS/FFmpeg work, Android timeouts and process death. The local Linux harness exercises the exact static shell script and real group signals; it is not evidence of Android SELinux/toybox behavior, Kotlin execution or extraction compatibility.
- Document-provider create/copy and SharedPreferences are not one atomic transaction. The URI is journaled immediately after creation; an OS kill in the tiny create-before-journal window can leave an empty provider document. Unavailable-provider deletion remains best effort and is reported/retried rather than silently replacing the recovery pointer.
- Complete binary-level third-party/source-license inventory for the exact APK before public distribution; bundled Python/FFmpeg archives contain additional components beyond the top-level wrapper license.

## Tests

SDK-free source guards plus Linux harmless subprocess protocol tests (no media):

```sh
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover \
  -s src-tauri/plugins/tauri-plugin-mobile-download/tests -v
```

Kotlin/JUnit behavior tests under `android/src/test/java/com/bruno/ytomp3/download/` cover policy, failed-export/folder/grant transitions, conversion events and the actual SDK-independent process runner. Runner tests use harmless Linux commands plus injectable launch paths/signals; they skip on non-Linux hosts. These Kotlin tests were not executed locally. In the Tauri-generated Android Gradle project, the conventional plugin module exposes:

```sh
./gradlew :tauri-plugin-mobile-download:testDebugUnitTest --no-daemon
```

If generated project naming changes, inspect `./gradlew projects` and use the corresponding module prefix. These tests never fetch media or initialize the native engine. See `tests/VALIDATION.md` for the observed RED→GREEN boundary and unexecuted gates.

## Primary references

- Maven metadata: https://repo.maven.apache.org/maven2/io/github/junkfood02/youtubedl-android/library/maven-metadata.xml
- Release source/API: https://github.com/yausername/youtubedl-android/tree/0.18.1
- Tauri exact CLI plugin template: https://github.com/tauri-apps/tauri/blob/tauri-cli-v2.12.4/crates/tauri-cli/templates/plugin/android/build.gradle.kts
- Tauri native activity callback example: https://github.com/tauri-apps/plugins-workspace/blob/v2/plugins/dialog/android/src/main/java/DialogPlugin.kt
- Tauri bridge source: https://github.com/tauri-apps/tauri/blob/tauri-v2.9.5/crates/tauri/mobile/android/src/main/java/app/tauri/plugin/Invoke.kt
- Android FGS types/timeouts: https://developer.android.com/develop/background-work/services/fgs/service-types
- Android SAF grants: https://developer.android.com/training/data-storage/shared/documents-files
- EJS pinned dependencies: https://github.com/yt-dlp/ejs/blob/0.3.1/package.json
