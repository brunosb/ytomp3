# Android extractor update design and audit

## Upstream audit (December 28, 2026)

Read the exact published `library-0.18.1-sources.jar` from Maven Central, including `YoutubeDL.kt` and `YoutubeDLUpdater.kt`, before selecting an updater:

- `YoutubeDL.updateYoutubeDL(context, UpdateChannel.STABLE)` is synchronized and returns `DONE`/`ALREADY_UP_TO_DATE`; its synchronization does **not** include this plugin's custom downloader.
- The updater fetches metadata through `objectMapper.readTree(URL)` without explicit network timeouts. Asset copying uses 5-second connect/10-second read timeouts but no overall deadline or integrity check.
- It compares persisted preference tags, deletes the entire installed yt-dlp directory before copying, and restores the **bundled** extractor on installation failure. This does not preserve the last working updated runtime.
- yt-dlp's own 2025.11.12 `Updater` Python API was also inspected: zip variants are overwritten in place, and missing release checksums only warn before allowing an unverified replacement. Blind CLI self-update is therefore not the live-file transaction used here either.

The wrapper remains pinned to **library/ffmpeg 0.18.1**. Its initialization/unpack paths and native dependencies are preserved. No native executable is downloaded by the new updater.

## Transaction

1. A user-initiated foreground job initializes the bootstrap runtimes, then enters the process-wide `RuntimeUpdateGate`. The same lock stays held through the actual process-group download/conversion and SAF export. The existing active-job slot also remains reserved until group termination and cleanup are confirmed.
2. `AndroidRuntimeTransaction` launches the packaged stdlib-only `yt-dlp-update.py` with the existing `ProcessGroupRunner`. The updater is a subprocess, not an unbounded in-process network task that could later replace files after a timeout.
3. Every job performs a fresh HTTPS GitHub `/repos/yt-dlp/yt-dlp/releases/latest` request (`Cache-Control: no-cache`), rejects drafts/prereleases/invalid tags, and requests the exact tag's `SHA2-256SUMS`. There is no timestamp/TTL/preference tag that skips this check on subsequent jobs.
4. Only the exact portable `yt-dlp` asset is eligible. The official SHA-256 manifest entry is mandatory; a GitHub asset digest, when present, must agree. HTTPS redirects are constrained to GitHub and its release-asset hosts; HTTP downgrade/credentials/nondefault ports/foreign hosts are rejected. No `.exe`, native Linux binary, third-party fork or nightly channel is selected.
5. The installed file is compared with the freshly verified official digest. If identical, it needs no replacement. Otherwise the downloaded payload must match SHA-256, be a Python ZIP with `__main__.py`, and contain bounded version metadata matching the resolved stable tag. It is written/fsynced to a candidate **adjacent to** the live file, never over the live engine. The helper has no install/rename operation.
6. After the updater process group has exited and disappeared, Kotlin probes the candidate (or identical live file) with the **packaged Python**, the normal engine environment, `--ignore-config --version`, and no media URL. The reported version must match. A future incompatible Python requirement causes fallback, not replacement.
7. Only after the probe succeeds and cancellation is checked does Kotlin fsync and `Files.move(..., ATOMIC_MOVE, REPLACE_EXISTING)`. There is no delete-first or nonatomic copy fallback. A failed rename leaves the original engine. Process death before commit leaves an uncommitted candidate; the next admitted job discards it. Process death during atomic rename leaves old or new complete bytes, not a half-written live file.
8. Cleanup removes only the candidate/job helper, and only when process-group termination is confirmed. Stop never becomes an offline fallback; no download follows a canceled check. Unconfirmed termination propagates as a fatal quarantine, retaining the active slot/cache as before.

SHA-256 over official HTTPS metadata/assets checks integrity and consistency. It is **not independent signature verification** or protection against compromise of GitHub/upstream publishing credentials. No claim of that stronger trust model is made.

## Bounds and fallback

- Network calls: 10-second socket timeout; metadata <=2 MiB, manifest <=512 KiB, zipapp <=32 MiB. The outer updater subprocess has a 60-second wall-clock budget, including DNS/redirect/slow-read cases that socket timeouts alone cannot bound.
- Version probe: 15-second wall-clock budget. Process-group teardown/output-drain bounds are additional to the operation deadline; the existing 30-minute total foreground-job cap still applies.
- No automatic retry loop. Every next explicit job retries the latest check. HTTP 403/rate limiting/offline/TLS/checksum/compatibility/atomic-rename failures retain the existing runtime and surface: **latest not verified; using existing runtime**, with retry/network/newer-APK guidance.
- The warning is retained in download/conversion/export progress and success/error terminal status, not flashed and silently replaced by a latest claim. Status schema remains `state/message/progress`.

## Python / EJS / QuickJS boundary

The current official stable release observed was **2026.12.12**. Its documented minimum Python is 3.11; the pinned Android package has Python 3.12.11. Its EJS vendor version is **0.9.0**, not the bootstrap package's 0.3.1. The current official zipapp includes `yt_dlp_ejs`; source inspection also confirms version/hash checking and version-matched `ejs:github` fallback.

The actual download command always keeps the packaged QuickJS path and now includes `--remote-components ejs:github`. This allows yt-dlp's own matching, hash-verified solver fetch when needed, with no development/hash bypass flags. Native QuickJS/Python are not updated behind the APK. Future requirements beyond them need an APK update. A successful `--version` probe does not establish JavaScript solving, FFmpeg behavior, extraction or HTTP 403 resolution on an Android device.

## Executed evidence

- Python SDK-free suite: 22 tests passed, including the exact updater helper with offline, wrong checksum/digest, missing manifest, HTML, wrong-version/prerelease/tag fixtures; transport timeout/size/redirect checks; real harmless Linux process-group protocol cases; source invariants.
- `RuntimeUpdateTest.kt`: 9 methods compiled/executed using JetBrains' Kotlin 2.2.21 service, with the **actual** Android-independent `RuntimeUpdateGate.kt`, injected updater/transaction adapters and real JUnit assertions. Covers every-job checking, offline warning/fallback, cancellation before/during checks and while waiting for the lock, update/download exclusion, staged probe and atomic-install failure, and fatal unsafe-process propagation. No source translation or simulated Kotlin result was used. A separate negative control removed the lock only in the submitted remote source; the serialization check failed with `Updater ran while another download was active`.
- Opt-in reproduction: `python .../tests/run_kotlin_checks.py --remote`. It uploads only the two public SDK-independent Kotlin files. Playground prohibits JUnit reflective discovery, so the script invokes the same annotated test methods directly; failed assertions/errors make it fail. This is not Gradle or Android execution.
- Real updater preparation against official release metadata/manifest/portable zipapp returned `2026.12.12`, **3,080,686 bytes**. A host-Python `--ignore-config --version` probe exited 0 with `2026.12.12`; the old fixture remained byte-for-byte unchanged. The temporary candidate was removed. These were release-engine requests only, never media requests.

`ProcessGroupRunnerTest.updaterDeadlineReapsBeforeFallbackAndRetry` is added for the remote Gradle/JVM suite; it is **not executed by the restricted playground** (which forbids subprocess creation). Full native compilation, packaged-Python execution, actual Android process-group deadlines/cancel, SAF/lifecycle tests and authorized device extraction remain release gates. No SDK/JDK/NDK was installed locally.

## Primary sources actually read

- Exact wrapper source JAR: https://repo.maven.apache.org/maven2/io/github/junkfood02/youtubedl-android/library/0.18.1/library-0.18.1-sources.jar
- Bootstrap official updater: https://raw.githubusercontent.com/yt-dlp/yt-dlp/2025.11.12/yt_dlp/update.py
- Stable release metadata: https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest
- Current dependencies: https://raw.githubusercontent.com/yt-dlp/yt-dlp/2026.12.12/README.md
- EJS hash/version and source selection: https://raw.githubusercontent.com/yt-dlp/yt-dlp/2026.12.12/yt_dlp/extractor/youtube/jsc/_builtin/ejs.py
- Current EJS vendor metadata: https://raw.githubusercontent.com/yt-dlp/yt-dlp/2026.12.12/yt_dlp/extractor/youtube/jsc/_builtin/vendor/_info.py
- QuickJS provider: https://raw.githubusercontent.com/yt-dlp/yt-dlp/master/yt_dlp/extractor/youtube/jsc/_builtin/quickjs.py
- Compiler-service endpoint/model: https://github.com/JetBrains/kotlin-compiler-server
