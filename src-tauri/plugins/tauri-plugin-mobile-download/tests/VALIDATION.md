# Local verification boundary

No Java, kotlinc or cargo executable was present (`shutil.which` returned null for each). No SDK/JDK/Rust installation, Gradle resolution, native compilation, full AAR/native archive download or remote-media test was performed.

## Executed RED → GREEN source checks

`python -m unittest discover -s src-tauri/plugins/tauri-plugin-mobile-download/tests -v`

Observed failures before implementation, then observed passing reruns:

1. URL/options policy: failed with `URL policy is not implemented`; passed after `DownloadPolicy.kt`.
2. SAF/recovery: failed with `SAF storage is missing`; passed after storage/state implementation.
3. Foreground engine: failed with `Foreground engine is missing`; passed after service/manifest implementation.
4. Rust/Kotlin API/ACL/build: failed with `Native Tauri bridge is missing`; passed after bridge/config implementation.
5. Explicit default ports: failed before accepting HTTP 80/HTTPS 443; passed after policy adjustment.
6. Terminal status: failed before preventing canceled/error jobs from later becoming done; passed after transition guard.
7. Cancel/export/cache guard: failed before retaining an export only after a committed done transition and non-symlink-following cleanup; passed after changes.
8. Main-thread safety: failed with `Live job reads must be nonblocking`; passed after volatile reads and main-thread guarded notification posts.
9. Offline-provider recovery: failed while recovery contacted `DocumentsContract.deleteDocument`; passed after deferring provider cleanup to an explicit retry and retaining the previous cache recovery pointer.

These checks inspect source invariants and configuration. They do not execute Kotlin policy, Android SAF, a foreground service, a native process or the Rust bridge. Passing them cannot establish runtime correctness.

## Reviewed native fix cycle (local execution)

Observed source RED → GREEN for journal cleanup before old-grant release, pending permission/start exclusion and terminal guard release, explicit conversion output events, and replacement of UUID/parent cancellation with owned OS process groups. An additional red check caught `--print` suppressing progress unless `--progress` is forced. Pinned yt-dlp source confirms the supported print stage is `post_process` (not `before_pp`). The original nine guards above are historical structural checks, not runtime proof; the current suite describes the replacement lifecycle.

`test_process_protocol.py` executes the **exact static launch script extracted from `ProcessGroupRunner.kt`** using Linux setsid and harmless Python/sleep processes:

- Before GO, closing stdin prevents payload execution.
- Spaces, quotes, semicolons and command substitution remain literal positional arguments.
- A TERM-ignoring child and grandchild demonstrably survive a parent-only kill (negative control), then group TERM/KILL removes them. The harness reaps adopted descendants using Linux child-subreaper support and asserts the entire group is absent.

These are actual shell/kernel subprocess tests, not Kotlin execution. No media, native archive, SDK/JDK installation or extraction was used. The wrapper's pinned source was read to verify unpack paths/environment/arguments; Android 26 source confirms `Os.getpgid` is hidden, so the implementation uses the public negative-PID kill probe instead.

The final local suite passed **16 tests: 13 source guards and 3 real subprocess protocol cases**. A separate repeat run passed **60 subprocess cases across 20 runs in 27.898 seconds**, with no skips. No Android behavior or Kotlin compilation is inferred from those results.

## Added, NOT executed locally

`FolderTransitionTest.kt` covers failed export → rejected offline folder change → restored provider → folder change/retry, rollback of a bad new grant, and re-granting the old tree before cleanup. `EngineOutputTest.kt` covers 100% download versus conversion and null conversion progress. `ProcessGroupRunnerTest.kt` exercises actual runner behavior on harmless Linux processes: literal args/bounded output, early/handshake cancellation, missing setsid rejection, output failure, fail-closed unconfirmed termination, descendant cancellation and a subsequent retry. These tests remain unexecuted locally.

`DownloadPolicyTest.kt` contains JVM/JUnit behavioral cases for canonical single-video URL acceptance, spoofing/credential/nondefault-port/playlist/redirect rejection, fixed MP3 options, safe export names, exact-one-nonempty-MP3 selection and rejection of an escaping symlink. Run the plugin's `testDebugUnitTest` Gradle task remotely using the generated app toolchain.

## Independent metadata evidence

Maven Central metadata reports `0.18.1` for both pinned artifacts. Range-only ZIP directory reads of the published AARs verified the ARM64 library basenames listed in README. Range-only reads of the upstream bundled runtime metadata verified `python3.12/`, bundled `yt_dlp_ejs` solver files, yt-dlp `2025.11.12` and EJS `0.3.1` version-source entries. No media or complete native archive was fetched.

Native compilation, APK verification, instrumentation, real-device lifecycle/storage tests and an authorized end-to-end extraction remain release gates, not completed tests.
