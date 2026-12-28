# YTOMP3 Android download components — third-party notices

This plugin is provided without warranty. Library artifacts `io.github.junkfood02.youtubedl-android:library:0.18.1` and `:ffmpeg:0.18.1` identify their license as GPL-3.0 in Maven Central. Upstream: yausername/youtubedl-android, with contributions including the JunkFood02 publishing lineage, https://github.com/yausername/youtubedl-android/tree/0.18.1 . Its source/build instructions are available there; retain notices and provide corresponding source/build information for binaries you actually distribute.

Included top-level license texts:

- GPL-3.0.txt: youtubedl-android wrapper license.
- yt-dlp-Unlicense.txt: yt-dlp source; the initial APK bundle contains 2025.11.12, https://github.com/yt-dlp/yt-dlp/tree/2025.11.12 . Before user-initiated jobs, the plugin checks and may install the latest official stable Python zipapp. Its bundled dependencies have their own licenses; the bootstrap version is not the version necessarily executing later.
- EJS-Unlicense.txt: initial bundled yt-dlp-ejs 0.3.1, https://github.com/yt-dlp/ejs/tree/0.3.1 . Updated yt-dlp zipapps may include a newer matching EJS, or fetch its hash-verified official solver via ejs:github. Review the exact upstream release notices when redistributing updated components.
- Astring-MIT.txt: Astring 1.9.0, copyright David Bonnet, https://github.com/davidbonnet/astring/tree/v1.9.0 .
- Meriyah-ISC.txt: Meriyah 6.1.4, copyright KFlash and contributors, https://github.com/meriyah/meriyah/tree/v6.1.4 .
- QuickJS-MIT.txt: QuickJS, copyright Fabrice Bellard and Charlie Gordon, https://bellard.org/quickjs/ . Upstream wrapper bundles the native runtime; retain the exact binary's accompanying notices when publishing.
- Python-PSF.txt: Python 3.12 license/history, Python Software Foundation and predecessors, https://github.com/python/cpython/tree/v3.12.11 . The Android bundle is a Termux-derived Python distribution and has additional bundled libraries.
- LGPL-2.1.txt and GPL-2.0.txt: FFmpeg's licensing options depend on its actual build configuration and linked components. These generic texts do not assert that an arbitrary FFmpeg build is LGPL-only. The wrapper artifacts themselves are identified as GPL-3.0. Sources/build guidance: https://github.com/yausername/youtubedl-android/blob/0.18.1/BUILD_FFMPEG.md and https://ffmpeg.org/legal.html .
- Apache-2.0.txt: AndroidX (Android Open Source Project) and the Apache option of Tauri's MIT/Apache dual license. AndroidX Activity 1.13.1 is used for Tauri activity-result callbacks. JUnit 4.13.2 is a test-only dependency under EPL-1.0 and is not packaged into the APK. Other transitive components may use additional licenses.

Distribution checklist: expose these notices and no-warranty statement in the application's licenses UI; preserve attribution; inventory the exact APK's transitive/native components; include their notices; and provide corresponding sources, patches and build scripts where required. The plugin asset bundle is a starting notice set, not certification of complete binary-license compliance. In particular, Python/FFmpeg ZIP containers can include OpenSSL, codecs and other libraries not individually enumerated here.

Use the application only for material you own or are authorized to download/convert. It does not bypass DRM or access controls.
